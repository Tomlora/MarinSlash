"""Test de bout en bout sur une base vide nommée fantasy_test, sans accès à API_SQL."""
import os
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from fonctions.fantasy import automation, calendar, database, service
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


def test_draft_swap_lock_score_and_replay(engine, monkeypatch):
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
