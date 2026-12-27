"""Test de bout en bout sur une base vide nommée fantasy_test, sans accès à API_SQL."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from fonctions.fantasy import (
    advisor,
    automation,
    planning,
    journal,
    manual,
    calendar,
    database,
    service,
    trades,
    events,
    management,
    market,
    panel,
    insights,
)
from fonctions.fantasy.lineups import get_lineup
from fonctions.fantasy.locks import week_bounds
from fonctions.fantasy.models import Competition, PlayerRole
from fonctions.fantasy.providers.base import (
    ProviderGame,
    ProviderMatch,
    ProviderPlayer,
    ProviderPlayerGameStats,
    ProviderTeam,
    ProviderTeamGameStats,
)
from fonctions.fantasy.results import store_games
from fonctions.fantasy.standings import best_lineup, correct, finalize, standings
from fonctions.fantasy.sync import _save_pool, _validate_snapshot


URL = os.environ.get("FANTASY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PostgreSQL fantasy_test non configuré")


@pytest.fixture
def engine(monkeypatch):
    assert make_url(URL).database == "fantasy_test"
    engine = create_engine(URL)
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    with engine.begin() as conn:
        assert not conn.execute(text("SELECT to_regnamespace('fantasy')")).scalar()
        ddl = Path(__file__).parents[1] / "scripts" / "create_fantasy.sql"
        conn.exec_driver_sql(ddl.read_text(encoding="utf-8"))
    try:
        database.prepare_season()
        database.prepare_season()
        assert database.schema_issues() == []
        yield engine
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP SCHEMA fantasy CASCADE")
        engine.dispose()


def _import_pool(teams, players):
    """Les scénarios de jeu utilisent un petit vivier déjà accepté par le fournisseur."""
    token = automation.claim("pool", False)
    assert token
    result = _save_pool(teams, players)
    automation.finish("pool", token, None)
    return result


@pytest.fixture
def drafted(engine, monkeypatch):
    league = service.create_league(guild_id=1, owner_discord_id=7, name="Test")
    keys = dict(league_id=league.league_id, guild_id=1)
    service.join_league(**keys, discord_user_id=8)
    with pytest.raises(service.FantasyServiceError, match="incomplets"):
        service.start_draft(**keys, requester_discord_id=7)

    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c) for c in Competition for i in range(2)]
    players = [
        ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
        for t in teams
        for r in PlayerRole
    ]
    assert _import_pool(teams, players).histories_opened == len(players)
    assert not _save_pool(teams, players).histories_opened
    assert service.list_leagues(1, 7)[0].mine
    assert not service.list_leagues(2, 7)
    board = service.start_draft(**keys, requester_discord_id=7)
    assert service.available_assets(league.league_id, 1, "player", "JUNGLE")
    for n in range(18):
        user = board.next_manager.discord_user_id
        suffix = str(user - 7)
        r = n // 2
        asset = [
            "LEC" + suffix + "TOP",
            "LFL" + suffix + "MID",
            "LEC" + suffix + "ADC",
            "LCS" + suffix + "SUPPORT",
            "LCS" + suffix + "JUNGLE",
            "LFL" + suffix + "TOP",
            "LCS" + suffix + "MID",
            "LFL" + suffix + "ADC",
            "LEC" + suffix,
        ][r]
        service.pick_asset(
            **keys, discord_user_id=user, asset_name=asset, asset_type="team" if r == 8 else "player"
        )
        board = service.get_draft_board(**keys)
        if n == 1:
            moved = [
                replace(p, role=PlayerRole.MID, competition=Competition.LCS, team_external_id="LCS0")
                if p.external_id == "LEC0TOP"
                else p
                for p in players
            ]
            assert _save_pool(teams, moved).histories_closed == 1
    assert board.draft_status == "completed"
    mine = dict(**keys, discord_user_id=7)
    with pytest.raises(service.FantasyServiceError, match="participes"):
        get_lineup(**keys, discord_user_id=9)
    with pytest.raises(service.FantasyServiceError, match="introuvable"):
        get_lineup(**dict(mine, guild_id=2))
    with pytest.raises(service.FantasyServiceError, match="Calendrier"):
        get_lineup(**mine, promote="LFL0TOP")
    token = automation.claim("schedule", False)
    assert token and not automation.claim("schedule", False)
    automation.finish("schedule", token, None)

    start, end = week_bounds(token)
    monkeypatch.setattr(calendar, "START", start)
    monkeypatch.setattr(calendar, "END", end)
    first = ProviderMatch("first", Competition.LFL, "Winter", end - timedelta(seconds=2), "LFL0", "LFL1")
    last = replace(
        first, external_id="last", competition=Competition.LEC, scheduled_at_utc=end - timedelta(seconds=1)
    )
    calendar.store_schedule([first, last])
    assert calendar.get_calendar().missing == ("LCS",)
    with pytest.raises(service.FantasyServiceError, match="Calendrier"):
        get_lineup(**mine, promote="LFL0TOP")
    calendar.store_schedule([replace(last, competition=Competition.LCS, external_id="lcs")])
    return keys, players, token, first, last


def test_draft_swap_lock_score_and_replay(engine, drafted):
    keys, players, token, first, last = drafted
    mine = dict(**keys, discord_user_id=7)
    swapped = get_lineup(**mine, promote="LFL0TOP")
    assert any(e.slot.value == "TOP" and e.player.handle == "LFL0TOP" for e in swapped.entries)
    # Un horaire avancé, suivi d'un report, ne rouvre jamais les autres ligues.
    with engine.connect() as conn:
        instant = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    early = replace(first, scheduled_at_utc=instant, status="completed", games_expected=2)
    calendar.store_schedule([early, last])
    calendar.store_schedule([replace(early, scheduled_at_utc=first.scheduled_at_utc)])
    assert calendar.get_calendar().deadline == instant
    with pytest.raises(service.FantasyServiceError, match="verrouillés"):
        get_lineup(**mine, promote="LEC0TOP")

    calendar.store_schedule([early, last])
    pending = calendar.pending_series()
    assert pending == {"first": Competition.LFL}
    stats = [
        ProviderPlayerGameStats(
            p.external_id, p.team_external_id, 3 if p.handle.endswith("TOP") else 0, 0, 0, 0
        )
        for p in players
        if p.competition == Competition.LFL
    ]
    game = ProviderGame(
        "m1",
        Competition.LFL,
        "test",
        "first",
        1,
        instant,
        instant,
        1800,
        "LFL0",
        stats,
        [ProviderTeamGameStats("LFL0", True), ProviderTeamGameStats("LFL1", False)],
    )
    assert store_games(pending, [game]) == 1
    before, controls = panel.render(**mine, view="direct")
    assert "1 manche(s) importée(s)" in before and "provisoire" in before
    assert "Actualiser" in controls[-1].to_dict()["components"][0]["label"]
    assert store_games(pending, [game, replace(game, external_game_id="m2", game_number=2)]) == 1
    assert "2 manche(s) importée(s)" in insights.report(**mine, view="direct")
    assert not calendar.pending_series()
    ranking = standings(**mine)
    assert dict(ranking.totals) == {7: 12, 8: 0}
    assert ranking.breakdowns[0]["TOP"] == (2, 12)
    assert not standings(**keys).breakdowns[0]
    # Un calendrier corrigé après coup doit reprendre les anciens titulaires.
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.league SET scoring_mode='normalized'"))
    assert dict(standings(**keys).totals) == {7: 6, 8: 0}
    calendar.store_schedule([replace(early, scheduled_at_utc=token)])
    assert dict(standings(**keys).totals) == {7: 0, 8: 0}
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.season SET starts_at=clock_timestamp()"))
    assert not standings(**keys).rounds


def test_advisor_projects_five_games_and_preserves_lineups(engine, drafted, monkeypatch):
    keys, *_ = drafted
    mine = dict(**keys, discord_user_id=7)
    original = get_lineup(**mine).entries
    assert "Pas encore de projection" in advisor.assistant(**mine)
    assert "insuffisant" in advisor.simulate(**mine, recipient=8, offered="LEC0", requested="LEC1")
    monkeypatch.setattr(calendar, "START", calendar.START - timedelta(days=7))
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.match_schedule SET best_of=3 WHERE external_id='first'"))
        conn.execute(text("""
            INSERT INTO fantasy.match_schedule(external_id,competition_code,scheduled_at_utc,status)
            VALUES ('previous','LFL',:at,'completed')
        """), dict(at=calendar.START))
        conn.execute(text("""
            INSERT INTO fantasy.game (external_game_id,schedule_id,competition_code,source,started_at)
            SELECT 'old' || n,m.id,'LFL','fixture',m.scheduled_at_utc+n*interval '1 hour'
            FROM fantasy.match_schedule m CROSS JOIN generate_series(1,6) n WHERE external_id='previous'
        """))
        conn.execute(text("""
            INSERT INTO fantasy.player_game_stats (game_id,player_id,kills)
            SELECT g.id,p.id,CASE WHEN g.external_game_id='old1' THEN 30 ELSE 3 END
            FROM fantasy.game g CROSS JOIN fantasy.pro_player p WHERE p.handle='LFL0TOP'
        """))
    suggestion = insights.report(**mine, view="assistant")
    assert "LFL0TOP" in suggestion and "+12.00" in suggestion and "5 manche(s)" in suggestion
    simulation = dict(**mine, recipient=8, offered="LFL0TOP", requested="LFL1TOP")
    result = advisor.simulate(**simulation)
    assert "-12.00" in result and "+12.00" in result and "aucune offre" in result
    assert not trades.list_trades(**mine)
    assert get_lineup(**mine).entries == original
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.league SET scoring_mode='normalized'"))
    assert "+6.00" in advisor.assistant(**mine)
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE fantasy.match_schedule SET team1_label='LEC0',team2_label='LEC1'
            WHERE external_id='last'
        """))
        conn.execute(text("""
            INSERT INTO fantasy.team_game_stats (game_id, team_id, won, barons)
            SELECT g.id,t.id,true,2 FROM fantasy.game g CROSS JOIN fantasy.pro_team t
            WHERE t.name='LEC0'
        """))
    assert "+6.00" in advisor.simulate(**mine, recipient=8, offered="LEC0", requested="LEC1")
    for changes in (dict(recipient=7), dict(recipient=9), dict(requested="LEC1"), dict(guild_id=2)):
        with pytest.raises(service.FantasyServiceError):
            advisor.simulate(**{**simulation, **changes})
    management.manage(**mine, action="prive")
    for view in ("direct", "assistant", "forme", "draft", "rivalites", "palmares"):
        with pytest.raises(service.FantasyServiceError, match="participes"):
            insights.report(**keys, discord_user_id=99, view=view)
        with pytest.raises(service.FantasyServiceError, match="introuvable"):
            insights.report(**dict(mine, guild_id=2), view=view)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.schedule_coverage SET refreshed_at=now()-interval '3 hours'"))
    with pytest.raises(service.FantasyServiceError, match="Calendrier"):
        advisor.assistant(**mine)


def test_trade_permissions_and_lifecycle(engine, drafted):
    keys, *_ = drafted
    me = dict(**keys, discord_user_id=7)
    other = dict(**keys, discord_user_id=8)
    base = dict(**me, recipient=8, offered="LEC0TOP", requested="LEC1TOP")
    assert len(trades.asset_choices(**me, owner=7, search="TOP")) == 2
    for changes in (
        dict(recipient=7),
        dict(recipient=9),
        dict(discord_user_id=9),
        dict(guild_id=2),
        dict(requested="LEC1"),
        dict(offered="LEC1TOP"),
        dict(offered="LCS0SUPPORT"),
        dict(offered="LEC0TOP,LFL0MID"),
    ):
        with pytest.raises(service.FantasyServiceError):
            trades.propose(**{**base, **changes})
    offer = trades.propose(**base)
    with pytest.raises(service.FantasyServiceError, match="déjà"):
        trades.propose(**base)
    assert trades.list_trades(**me)[0].id == trades.list_trades(**other)[0].id == offer.id
    assert not trades.list_trades(**keys, discord_user_id=9)
    for user, action in [(7, "accepted"), (7, "declined"), (8, "cancelled"), (9, "accepted")]:
        with pytest.raises(service.FantasyServiceError):
            trades.resolve(**keys, discord_user_id=user, trade_id=offer.id, action=action)
    trades.resolve(**other, trade_id=offer.id, action="declined")
    with pytest.raises(service.FantasyServiceError):
        trades.resolve(**other, trade_id=offer.id, action="accepted")
    second = trades.propose(**base)
    trades.resolve(**me, trade_id=second.id, action="cancelled")
    assert not trades.list_trades(**me)
    assert not trades.list_trades(**other, history=True)
    third = trades.propose(**base)
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO fantasy.trade_asset (trade_id,from_manager_id,player_id)
            SELECT :offer,manager_id,player_id FROM fantasy.roster_asset WHERE player_id IS NOT NULL LIMIT 1
        """),
            {"offer": third.id},
        )
    with pytest.raises(service.FantasyServiceError, match="1 contre 1"):
        trades.resolve(**other, trade_id=third.id, action="accepted")


def test_cross_role_and_team_trade_preserve_history(engine, drafted):
    keys, _, token, first, last = drafted
    me = dict(**keys, discord_user_id=7)
    other = dict(**keys, discord_user_id=8)
    offer = trades.propose(**me, recipient=8, offered="LEC0TOP", requested="LFL1MID")
    trades.resolve(**other, trade_id=offer.id, action="accepted")
    mine = get_lineup(**me)
    assert next(e.player.handle for e in mine.entries if e.slot.value == "TOP") == "LFL0TOP"
    assert next(e.player.handle for e in mine.entries if e.slot.value == "MID") == "LFL0MID"
    assert any(e.player and e.player.handle == "LFL1MID" for e in mine.entries)
    team = trades.propose(**other, recipient=7, offered="LEC1", requested="LEC0")
    trades.resolve(**me, trade_id=team.id, action="accepted")
    assert next(e.team.name for e in get_lineup(**me).entries if e.team) == "LEC1"
    assert len(trades.list_trades(**keys, discord_user_id=9, history=True)) == 2
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM fantasy.roster_history WHERE valid_until IS NULL")
            ).scalar()
            == 18
        )
        assert conn.execute(text("SELECT count(*) FROM fantasy.roster_asset")).scalar() == 18
    # Une limite corrigée avant les échanges conserve les deux propriétaires initiaux pour le score.
    calendar.store_schedule([replace(first, scheduled_at_utc=token), last])
    frozen = get_lineup(**me)
    assert next(e.team.name for e in frozen.entries if e.team) == "LEC0"
    assert next(e.player.handle for e in frozen.entries if e.slot.value == "TOP") == "LEC0TOP"


def test_competing_acceptances_only_one_transfer(engine, drafted):
    keys, *_ = drafted
    args = dict(**keys, discord_user_id=7, recipient=8, offered="LEC0TOP")
    offers = [trades.propose(**args, requested=p) for p in ("LEC1TOP", "LFL1TOP")]

    def accept(offer):
        try:
            trades.resolve(**keys, discord_user_id=8, trade_id=offer.id, action="accepted")
            return True
        except service.FantasyServiceError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(accept, offers)) == 1
    assert not trades.list_trades(**keys, discord_user_id=7)
    with engine.connect() as conn:
        assert sorted(conn.execute(text("SELECT status FROM fantasy.trade")).scalars()) == [
            "accepted",
            "invalidated",
        ]


def test_expiration_and_rollback(engine, drafted, monkeypatch):
    keys, _, token, first, last = drafted
    args = dict(**keys, discord_user_id=7, recipient=8, offered="LEC0TOP", requested="LEC1TOP")
    offer = trades.propose(**args)
    respond = dict(**keys, discord_user_id=8, trade_id=offer.id, action="accepted")
    # Une clôture survenant pendant les écritures doit annuler tout le transfert.
    original = trades._time
    calls = []

    def boundary(conn, deadline):
        calls.append(True)
        return original(conn, deadline if len(calls) == 1 else token)

    with monkeypatch.context() as m:
        m.setattr(trades, "_time", boundary)
        with pytest.raises(service.FantasyServiceError, match="limite"):
            trades.resolve(**respond)
    assert trades.list_trades(**keys, discord_user_id=7)[0].id == offer.id
    assert any(
        e.player and e.player.handle == "LEC0TOP" for e in get_lineup(**keys, discord_user_id=7).entries
    )
    calendar.store_schedule([replace(first, scheduled_at_utc=token), last])
    with pytest.raises(service.FantasyServiceError, match="verrouillés"):
        trades.resolve(**respond)
    with pytest.raises(service.FantasyServiceError, match="verrouillés"):
        trades.propose(**args)
    assert not trades.list_trades(**keys, discord_user_id=8)
    trades.expire_offers()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM fantasy.trade")).scalar() == "invalidated"


def test_calendar_fallback_and_recovery(engine, drafted):
    keys, _, _, first, last = drafted
    with engine.begin() as conn:
        conn.execute(
            text("""UPDATE fantasy.schedule_coverage SET refreshed_at=now()-interval '3 hours'
                            WHERE competition_code='LEC'""")
        )
    calendar.store_schedule([first])
    assert calendar.get_calendar().missing == ("LEC",)
    with pytest.raises(service.FantasyServiceError, match="Calendrier"):
        market.claim(**keys, discord_user_id=7, release="LEC0TOP", recruit="X")
    earlier = last.scheduled_at_utc - timedelta(seconds=5)
    calendar.store_schedule([replace(last, external_id="riot:1", scheduled_at_utc=earlier)])
    cal = calendar.get_calendar()
    assert cal.backup == ("LEC",) and cal.deadline == earlier and len(cal.matches) == 3
    with pytest.raises(service.FantasyServiceError, match="Validation suspendue"):
        finalize(**keys, discord_user_id=7, action="terminer")
    calendar.store_schedule([last])
    cal = calendar.get_calendar()
    assert not cal.backup and not cal.stale and cal.deadline == earlier and len(cal.matches) == 3


def test_market_competition_and_interactive_panel(engine, drafted):
    keys, players, *_ = drafted
    mine = dict(**keys, discord_user_id=7)
    assert len(get_lineup(**mine, target=8).entries) == 9
    with pytest.raises(service.FantasyServiceError):
        get_lineup(**mine, target=8, promote="LFL1TOP")
    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c) for c in Competition for i in range(3)]
    pool = [
        ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
        for t in teams
        for r in PlayerRole
    ]
    _save_pool(teams, pool)
    rows = market.market(**mine, role="TOP", code="LFL")
    assert len(rows) == 1
    recruit = rows[0].token
    release = trades.asset_choices(**mine, owner=7, search="LEC0TOP")[0]["value"]
    for args in [
        dict(),
        dict(view="opponent", selected="8"),
        dict(view="marche"),
        dict(view="marche", selected=recruit),
        dict(view="marche", selected=recruit, release=release),
    ]:
        body, controls = panel.render(**mine, **args)
        assert len(body) <= 2000
        assert all(len(c["custom_id"]) <= 100 for row in controls for c in row.to_dict()["components"])
    assert "LEC2TOP" in insights.profiles(["LEC2TOP", "LFL2TOP"])
    offer = trades.propose(**mine, recipient=8, offered="LEC0TOP", requested="LEC1TOP")
    with pytest.raises(service.FantasyServiceError):
        market.claim(**mine, release="LCS0JUNGLE", recruit=recruit)
    assert market.claim(**mine, release=release, recruit=recruit)
    assert not trades.list_trades(**mine)
    with pytest.raises(service.FantasyServiceError):
        trades.resolve(**keys, discord_user_id=8, trade_id=offer.id, action="accepted")
    with pytest.raises(service.FantasyServiceError):
        market.claim(**keys, discord_user_id=8, release="LEC1TOP", recruit=recruit)
    assert any(e.player and e.player.handle == "LFL2TOP" for e in get_lineup(**mine).entries)
    assert market.claim(**mine, release="LEC0", recruit="LFL2")


def test_competing_free_agent_claims(engine, drafted):
    keys, *_ = drafted

    def claim(user):
        try:
            return market.claim(**keys, discord_user_id=user, release=f"LEC{user - 7}TOP", recruit="LCS0TOP")
        except service.FantasyServiceError:
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(claim, [7, 8]))
    assert sum(bool(result) for result in results) == 1
    rosters = [get_lineup(**keys, discord_user_id=u).entries for u in (7, 8)]
    assert sum(e.player.handle == "LCS0TOP" for group in rosters for e in group if e.player) == 1


def test_private_alert_and_deadline_reminder(engine, drafted):
    keys, _, token, first, _ = drafted
    management.manage(**keys, discord_user_id=7, action="salon", channel=123)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.pro_player SET substitute=true WHERE handle='LFL0MID'"))
    calendar.store_schedule(
        [replace(first, scheduled_at_utc=min(first.scheduled_at_utc, token + timedelta(minutes=30)))]
    )
    events.review_league(**keys)
    notices = events.take_notices()
    assert any(n.event_key.startswith("lock:") and n.private_user is None for n in notices)
    assert any("LFL0MID annoncé remplaçant" in n.body and n.private_user == 7 for n in notices)
    for n in notices:
        events.delivered(n)
    events.review_league(**keys)
    assert not events.take_notices()


def test_draft_requires_current_pool_and_private_picks_require_membership(engine):
    league = service.create_league(guild_id=1, owner_discord_id=7, name="Privée", invite="secret")
    keys = dict(guild_id=1, league_id=league.league_id)
    service.join_league(**keys, discord_user_id=8, code="secret")
    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c) for c in Competition for i in range(16)]
    players = [
        ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
        for t in teams
        for r in PlayerRole
    ]
    _validate_snapshot(teams, players)
    _save_pool(teams, players)
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO fantasy.sync_job (kind,source,last_success_at)
                             VALUES ('pool','leaguepedia-2026',now())"""))
    with pytest.raises(service.FantasyServiceError, match="2027"):
        service.start_draft(**keys, requester_discord_id=7)

    token = automation.claim("pool", False)
    automation.finish("pool", token, "Effectifs en attente")
    with pytest.raises(service.FantasyServiceError, match="2027"):
        service.start_draft(**keys, requester_discord_id=7)

    # Un incident après une première réussite conserve le dernier vivier 2027 valide.
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.sync_job SET last_attempt_at=NULL WHERE kind='pool'"))
    _import_pool(teams, players)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.sync_job SET last_attempt_at=NULL WHERE kind='pool'"))
    automation.finish("pool", automation.claim("pool", False), "Incident temporaire")
    service.start_draft(**keys, requester_discord_id=7)
    with pytest.raises(service.FantasyServiceError, match="participes"):
        service.pick_asset(**keys, discord_user_id=9, asset_type="player", asset_name="LCS0TOP")
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.draft SET pick_deadline=clock_timestamp()"))
    events.advance_turns()
    assert service.get_draft_board(**keys, viewer=7).completed_picks == 1


def test_legacy_picks_preserve_competition_and_starter_role(engine, drafted):
    keys, _, token, first, _ = drafted
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.draft_pick SET draft_role=NULL, draft_competition=NULL"))
        conn.execute(text("DELETE FROM fantasy.operation_version WHERE version=3"))
    calendar.store_schedule([replace(first, scheduled_at_utc=token)])
    for _ in range(2):
        # LEC0TOP est devenu MID en LCS après sa sélection.
        assets = standings(**keys).rounds[0][0].data
        assert len(assets) == 2
        assert all(len(best_lineup(roster)) == 6 for roster in assets.values())
        player = next(a for group in assets.values() for a in group if a["name"] == "LEC0TOP")
        assert (player["role"], player["code"]) == ("TOP", "LEC")
        lineup = get_lineup(**keys, discord_user_id=7)
        starter = next(e.player for e in lineup.entries if e.slot.value == "TOP")
        assert (starter.handle, starter.role, starter.competition) == ("LEC0TOP", PlayerRole.TOP, Competition.LEC)
        database.prepare_season()
    with engine.connect() as conn:
        saved = conn.execute(text("""SELECT dp.draft_role,dp.draft_competition
               FROM fantasy.draft_pick dp JOIN fantasy.pro_player p ON p.id=dp.player_id
               WHERE p.handle='LEC0TOP'""")).one()
        assert tuple(saved) == ("TOP", "LEC")


def test_manager_draft_and_autopicks(engine):
    league = service.create_league(guild_id=1, owner_discord_id=7, name="Timer")
    keys = dict(guild_id=1, league_id=league.league_id)
    mine = dict(**keys, discord_user_id=7)
    other = dict(**keys, discord_user_id=8)
    service.join_league(**other)
    management.manage(**other, action="quitter")
    service.join_league(**other)
    management.manage(**mine, action="exclure", target=8)
    with pytest.raises(service.FantasyServiceError, match="Exclusion"):
        service.join_league(**other)
    management.manage(**mine, action="reintegrer", target=8)
    service.join_league(**other)
    with pytest.raises(service.FantasyServiceError):
        management.manage(**other, action="salon", channel=123)
    management.manage(**mine, action="transferer", target=8)
    management.manage(**other, action="salon", channel=None)
    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c) for c in Competition for i in range(3)]
    players = [
        ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
        for t in teams
        for r in PlayerRole
    ]
    _import_pool(teams, players)
    service.start_draft(**keys, requester_discord_id=8, seconds=60, channel_id=456)
    assert not events.take_notices()
    management.manage(**other, action="salon", channel=123)
    management.manage(**other, action="pause")
    assert service.get_draft_board(**keys).paused
    events.advance_turns()
    with pytest.raises(service.FantasyServiceError, match="pause"):
        service.pick_asset(**other, asset_type="player", asset_name="LEC0TOP")
    management.manage(**other, action="reprendre")
    (resumed,) = events.take_notices()
    assert "Reprise" in resumed.body
    management.manage(**other, action="annuler")
    assert service.get_league(**keys).status == "registration"
    service.start_draft(**keys, requester_discord_id=8, seconds=60)
    (notice,) = events.take_notices()
    assert notice.channel_id == 123
    events.delivered(notice)
    assert not events.take_notices()
    for _ in range(18):
        with engine.begin() as conn:
            conn.execute(text("UPDATE fantasy.draft SET pick_deadline=clock_timestamp()"))
        events.advance_turns()
    board = service.get_draft_board(**keys)
    assert len(board.picks) == 18 and board.draft_status == "completed"
    management.manage(**other, action="remplacer", target=7, replacement=9)
    assert len(get_lineup(**keys, discord_user_id=9).entries) == 9
    with pytest.raises(service.FantasyServiceError):
        get_lineup(**mine)


def test_freeze_correction_archive_and_new_season(engine, drafted):
    keys, players, token, first, last = drafted
    mine = dict(**keys, discord_user_id=7)
    management.manage(**mine, action="salon", channel=123)
    # Semaine de test raccourcie, terminée et totalement importée.
    calendar.store_schedule([replace(first, scheduled_at_utc=token, status="completed", games_expected=1)])
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.match_schedule SET status='cancelled' WHERE external_id<>'first'"))
        conn.execute(text("UPDATE fantasy.play_week SET ends_at=clock_timestamp()"))
    stats = [
        ProviderPlayerGameStats(p.external_id, p.team_external_id, 3 if p.handle == "LFL0MID" else 0, 0, 0, 0)
        for p in players
        if p.competition == Competition.LFL
    ]
    game = ProviderGame(
        "m1",
        Competition.LFL,
        "test",
        "first",
        1,
        token,
        token,
        1800,
        "LFL0",
        stats,
        [ProviderTeamGameStats("LFL0", True), ProviderTeamGameStats("LFL1", False)],
    )
    store_games(["first"], [game])
    events.review_league(**keys)
    board = standings(**mine)
    assert board.rounds[0][0].closed and board.table[0][0] == 7 and board.table[0][1][0] == 3
    for view in ("duels", "records", "simulation", "manches", "equipe"):
        assert insights.report(**mine, view=view)
    assert "1 / 0 / 0" in insights.report(**mine, view="rivalites")
    assert "6.00 pts" in insights.report(**mine, view="forme")
    assert "/10" in insights.report(**mine, view="draft")
    (recap,) = events.take_notices()
    assert "MVP" in recap.body and "Confrontations" in recap.body
    events.delivered(recap, 987)
    events.review_league(**keys)
    assert not events.take_notices()
    change = dict(**mine, game=1, asset="LFL0MID", field="kills", value=0, reason="Vérification")
    with pytest.raises(service.FantasyServiceError, match="Rouvre"):
        correct(**change)
    finalize(**mine, action="rouvrir", number=1)
    correct(**change)
    events.review_league(**keys)
    assert not standings(**mine).rounds[0][0].closed
    assert "Aucun duel" in insights.report(**mine, view="rivalites")
    finalize(**mine, action="valider", number=1)
    assert all(row[0] == 1 for _, row in standings(**mine).table)
    (revision,) = events.take_notices()
    assert "corrigés" in revision.body
    assert events.recap_details(revision)[2] == 987
    assert "kills" in journal.history(**mine, kind="corrections")
    assert "🏆" in finalize(**mine, action="terminer")
    assert "0 / 1 / 0" in insights.report(**mine, view="rivalites")
    with engine.connect() as conn:
        weekly = conn.scalar(text("SELECT summary->'weekly' FROM fantasy.season_archive"))
        assert len(weekly) == 1
        assert set(dict(next(iter(weekly.values())))) == {7, 8}
    management.manage(**mine, action="split", name="Printemps 2027")
    management.manage(**mine, action="remplacer", target=8, replacement=10)
    assert "<@8>" in insights.report(**mine, view="rivalites")
    assert "<@8>" in insights.report(**mine, view="palmares")
    assert "Saison 2027" in insights.archive(**keys)
    assert "Coach" in insights.archive(**keys)
    assert service.get_league(**keys).season_name == "Printemps 2027"
    assert service.get_draft_board(**keys).draft_id is None
    assert service.start_draft(**keys, requester_discord_id=7).next_manager


def test_private_recovery_and_cancellation(engine):
    league = service.create_league(guild_id=1, owner_discord_id=7, name="Privée", invite="secret")
    keys = dict(guild_id=1, league_id=league.league_id)
    assert not service.list_leagues(1, 8)
    with pytest.raises(service.FantasyServiceError):
        service.get_league(**keys, viewer=8)
    with pytest.raises(service.FantasyServiceError):
        service.join_league(**keys, discord_user_id=8, code="invalide")
    service.join_league(**keys, discord_user_id=8, code="secret")
    management.recover(**keys, old_owner=7, successor=8, admin=10)
    with pytest.raises(service.FantasyServiceError):
        management.recover(**keys, old_owner=7, successor=7, admin=10)
    args = dict(**keys, discord_user_id=8)
    assert "Reprise" in journal.history(**args, kind="managers")
    management.manage(**args, action="prive")
    with pytest.raises(service.FantasyServiceError):
        service.join_league(**keys, discord_user_id=9, code="secret")
    management.manage(**args, action="supprimer")
    assert service.get_league(**keys).status == "cancelled" and not service.list_leagues(1, 8)


def test_draft_invites_preferences_and_automatic_start(engine):
    keys = dict(
        league_id=service.create_league(guild_id=1, owner_discord_id=7, name="Plan").league_id, guild_id=1
    )
    args = dict(**keys, discord_user_id=7)
    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c) for c in Competition for i in range(2)]
    _import_pool(
        teams,
        [
            ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
            for t in teams
            for r in PlayerRole
        ],
    )
    planning.schedule(**args, date="12/01/2090 18:00", channel=123)
    service.join_league(**keys, discord_user_id=8)
    assert {n.private_user for n in events.take_notices()} == {None, 7, 8}
    for u in (7, 8):
        planning.preference(**keys, discord_user_id=u, action="ajouter", name="LCS1MID")
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.league SET draft_at=now()-interval '1 minute'"))
    events.advance_turns()
    current = service.get_draft_board(**keys).next_manager.discord_user_id
    other = 8 if current == 7 else 7
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.draft SET pick_deadline=clock_timestamp()"))
    assert "LCS1MID" in planning.preference(**keys, discord_user_id=current)
    for action in ("ajouter", "retirer", "vider"):
        with pytest.raises(service.FantasyServiceError, match="Temps écoulé"):
            planning.preference(**keys, discord_user_id=current, action=action, name="LCS1MID")
    planning.preference(**keys, discord_user_id=other, action="vider")
    events.advance_turns()
    board = service.get_draft_board(**keys)
    assert board.picks[0].asset_name == "LCS1MID" and len(board.picks) == 1


def test_plan_only_applied_when_open(engine, drafted, monkeypatch):
    keys, *_ = drafted
    args = dict(**keys, discord_user_id=7)
    cal = calendar.get_calendar()
    with pytest.raises(service.FantasyServiceError):
        planning.plan(**args, name="LFL0TOP")
    monkeypatch.setattr(planning, "read_calendar", lambda *a, **kw: replace(cal, deadline=cal.now))
    planning.plan(**args, name="LFL0TOP")
    planning.apply_due()

    def starter():
        return next(e.player.handle for e in get_lineup(**args).entries if e.slot.value == "TOP")

    assert starter() == "LEC0TOP"
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.lineup_plan SET starts_at=:at"), dict(at=cal.start))
    monkeypatch.setattr(planning, "read_calendar", calendar.read_calendar)
    planning.apply_due()
    assert starter() == "LFL0TOP"
    assert "Plan appliqué" in journal.history(**args, kind="mercato")


def test_two_substitutions_validate_the_final_lineup_after_jsonb_roundtrip(engine, drafted, monkeypatch):
    keys, *_ = drafted
    args = dict(**keys, discord_user_id=7)
    cal = calendar.get_calendar()
    with engine.begin() as conn:
        conn.execute(text("""UPDATE fantasy.draft_pick dp SET draft_competition=CASE p.handle
            WHEN 'LEC0ADC' THEN 'LCS' WHEN 'LFL0TOP' THEN 'LFL' ELSE 'LEC' END
            FROM fantasy.pro_player p WHERE p.id=dp.player_id"""))
    # Un remplacement isolé à l'ADC laisserait cinq titulaires LEC.
    with pytest.raises(service.FantasyServiceError, match="deux championnats"):
        get_lineup(**args, promote="LFL0ADC")
    monkeypatch.setattr(planning, "read_calendar", lambda *a, **kw: replace(cal, deadline=cal.now))
    planning.plan(**args, name="LFL0TOP")
    planning.plan(**args, name="LFL0ADC")
    assert "LFL0ADC" in planning.plan(**args)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.lineup_plan SET starts_at=:at"), dict(at=cal.start))
    monkeypatch.setattr(planning, "read_calendar", calendar.read_calendar)
    planning.apply_due()
    starters = {e.player.handle for e in get_lineup(**args).entries if e.slot.value in {"ADC", "TOP"}}
    assert starters == {"LFL0TOP", "LFL0ADC"}
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT count(DISTINCT valid_from) FROM fantasy.roster_history
                                   WHERE reason='substitution'""")).scalar() == 1


def test_alerts_and_inbox(engine, drafted):
    keys, *_ = drafted
    events.set_monitor(1, 100)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.sync_job SET failing_since=now()-interval '4 hours'"))
    events.monitor()
    events.monitor()
    (notice,) = events.take_notices()
    assert notice.channel_id == 100
    assert "Import schedule" in journal.history(**keys, discord_user_id=7, kind="notifications")
    assert "Import schedule" not in journal.history(**keys, discord_user_id=8, kind="notifications")


def test_bad_game_does_not_cancel_batch_and_manual_repair(engine, drafted):
    keys, players, token, first, last = drafted
    calendar.store_schedule([replace(first, scheduled_at_utc=token, status="completed", games_expected=2)])
    stats = [
        ProviderPlayerGameStats(p.external_id, p.team_external_id, 0, 0, 0, 0)
        for p in players
        if p.competition == Competition.LFL
    ]
    game = ProviderGame(
        "good",
        Competition.LFL,
        "test",
        "first",
        1,
        token,
        token,
        1800,
        "LFL0",
        stats,
        [ProviderTeamGameStats("LFL0", True), ProviderTeamGameStats("LFL1", False)],
    )
    bad = replace(game, game_number=2, external_game_id="bad", player_stats=stats[:9])
    assert store_games(["first"], [bad, game]) == 1
    assert manual.missing_games()[0]["imported"] == [1]
    data = dict(
        series="first",
        number=2,
        start=token.isoformat(),
        duration=1800,
        teams=[
            dict(
                id=team,
                won=team == "LFL0",
                barons=0,
                dragons=1,
                towers=4,
                first_blood=False,
                players=[
                    dict(
                        id=p.external_id,
                        role=p.role.value,
                        kills=2,
                        deaths=1,
                        assists=0,
                        cs=280,
                        triple=0,
                        quadra=0,
                        penta=0,
                    )
                    for p in players
                    if p.team_external_id == team
                ],
            )
            for team in ("LFL0", "LFL1")
        ],
    )
    manual.supplement(data, 7, "Vérification")
    assert manual.missing_games()
    manual.supplement(data, 7, "Vérification", True)
    assert not manual.missing_games()
    assert store_games(["first"], [replace(game, game_number=2, external_game_id="return")]) == 0
    assert standings(**keys).rounds[0][0].games == 2
