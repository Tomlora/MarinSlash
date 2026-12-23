"""Test de bout en bout sur une base vide nommée fantasy_test, sans accès à API_SQL."""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from fonctions.fantasy import automation, calendar, database, service, trades
from fonctions.fantasy.lineups import get_lineup
from fonctions.fantasy.locks import week_bounds
from fonctions.fantasy.models import Competition, PlayerRole
from fonctions.fantasy.providers.base import (
    ProviderGame, ProviderMatch, ProviderPlayer, ProviderPlayerGameStats,
    ProviderTeam, ProviderTeamGameStats,
)
from fonctions.fantasy.results import store_games
from fonctions.fantasy.standings import standings
from fonctions.fantasy.sync import _save_pool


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


@pytest.fixture
def drafted(engine, monkeypatch):
    league = service.create_league(guild_id=1, owner_discord_id=7, name="Test")
    keys = dict(league_id=league.league_id, guild_id=1)
    service.join_league(**keys, discord_user_id=8)
    with pytest.raises(service.FantasyServiceError, match="incomplets"):
        service.start_draft(**keys, requester_discord_id=7)

    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c)
             for c in Competition for i in range(2)]
    players = [ProviderPlayer(t.name+r.value, t.name+r.value, r, t.name, t.competition)
               for t in teams for r in PlayerRole]
    assert _save_pool(teams, players).histories_opened == len(players)
    assert not _save_pool(teams, players).histories_opened
    assert service.list_leagues(1, 7)[0].mine
    assert not service.list_leagues(2, 7)
    board = service.start_draft(**keys, requester_discord_id=7)
    assert service.available_assets(league.league_id, 1, "player", "JUNGLE")
    for n in range(18):
        user = board.next_manager.discord_user_id
        suffix = str(user - 7)
        r = n // 2
        asset = ["LEC"+suffix+"TOP", "LFL"+suffix+"MID", "LEC"+suffix+"ADC",
                 "LCS"+suffix+"SUPPORT", "LCS"+suffix+"JUNGLE", "LFL"+suffix+"TOP",
                 "LCS"+suffix+"MID", "LFL"+suffix+"ADC", "LEC"+suffix][r]
        service.pick_asset(**keys, discord_user_id=user, asset_name=asset,
                           asset_type="team" if r == 8 else "player")
        board = service.get_draft_board(**keys)
        if n == 1:
            moved = [replace(p, role=PlayerRole.MID, competition=Competition.LCS, team_external_id="LCS0")
                     if p.external_id == "LEC0TOP" else p for p in players]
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
    first = ProviderMatch("first", Competition.LFL, "Winter", end-timedelta(seconds=2), "LFL0", "LFL1")
    last = replace(first, external_id="last", competition=Competition.LEC,
                   scheduled_at_utc=end-timedelta(seconds=1))
    calendar.store_schedule([first, last])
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
    stats = [ProviderPlayerGameStats(p.external_id, p.team_external_id,
             3 if p.handle.endswith("TOP") else 0, 0, 0, 0) for p in players if p.competition == Competition.LFL]
    game = ProviderGame("m1", Competition.LFL, "test", "first", 1, instant, instant, 1800, "LFL0",
                        stats, [ProviderTeamGameStats("LFL0", True), ProviderTeamGameStats("LFL1", False)])
    assert store_games(pending, [game]) == 1
    assert store_games(pending, [game, replace(game, external_game_id="m2", game_number=2)]) == 1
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


def test_trade_permissions_and_lifecycle(engine, drafted):
    keys, *_ = drafted
    me = dict(**keys, discord_user_id=7)
    other = dict(**keys, discord_user_id=8)
    base = dict(**me, recipient=8, offered="LEC0TOP", requested="LEC1TOP")
    assert len(trades.asset_choices(**me, owner=7, search="TOP")) == 2
    for changes in (dict(recipient=7), dict(recipient=9), dict(discord_user_id=9), dict(guild_id=2),
                    dict(requested="LEC1"), dict(offered="LEC1TOP"), dict(offered="LCS0SUPPORT"),
                    dict(offered="LEC0TOP,LFL0MID")):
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
        conn.execute(text("""
            INSERT INTO fantasy.trade_asset (trade_id,from_manager_id,player_id)
            SELECT :offer,manager_id,player_id FROM fantasy.roster_asset WHERE player_id IS NOT NULL LIMIT 1
        """), {"offer": third.id})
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
        assert conn.execute(text("SELECT count(*) FROM fantasy.roster_history WHERE valid_until IS NULL")).scalar() == 18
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
        assert sorted(conn.execute(text("SELECT status FROM fantasy.trade")).scalars()) == ["accepted", "invalidated"]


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
    assert any(e.player and e.player.handle == "LEC0TOP"
               for e in get_lineup(**keys, discord_user_id=7).entries)
    calendar.store_schedule([replace(first, scheduled_at_utc=token), last])
    with pytest.raises(service.FantasyServiceError, match="verrouillés"):
        trades.resolve(**respond)
    with pytest.raises(service.FantasyServiceError, match="verrouillés"):
        trades.propose(**args)
    assert not trades.list_trades(**keys, discord_user_id=8)
    trades.expire_offers()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM fantasy.trade")).scalar() == "invalidated"
