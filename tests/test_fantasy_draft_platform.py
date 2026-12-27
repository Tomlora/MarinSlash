"""Un seul lieu de sélection par draft, quel que soit le point d’entrée de la ligue."""

import pytest
from sqlalchemy import text

from fonctions.fantasy import database, events, management, planning, service
from fonctions.fantasy.models import Competition, PlayerRole
from fonctions.fantasy.providers.base import ProviderPlayer, ProviderTeam
import test_fantasy_postgres as fixtures


engine = fixtures.engine
postgres = pytest.mark.skipif(not fixtures.URL, reason="PostgreSQL fantasy_test non configuré")


def test_draft_directions(monkeypatch):
    monkeypatch.delenv("FANTASY_WEB_URL", raising=False)
    assert service.draft_destination("web", 42) == "sur le site Fantasy"
    assert "/fantasy draft_pick" in service.draft_destination("discord", 42)
    with pytest.raises(service.FantasyServiceError):
        service.draft_destination("mixte", 42)


@pytest.fixture
def league(engine, monkeypatch):
    monkeypatch.setenv("FANTASY_WEB_URL", "https://fantasy.example.org/")
    teams = [ProviderTeam(f"{c.value}{i}", f"{c.value}{i}", None, c) for c in Competition for i in range(2)]
    fixtures._import_pool(
        teams,
        [
            ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
            for t in teams
            for r in PlayerRole
        ],
    )
    created = service.create_league(guild_id=1, owner_discord_id=7, name="Mixte")
    keys = dict(league_id=created.league_id, guild_id=1)
    management.manage(**keys, discord_user_id=7, action="salon", channel=123)
    return keys


@postgres
def test_web_picks_pause_autopick_and_restart(engine, league):
    service.join_league(**league, discord_user_id=8)
    owner = dict(**league, discord_user_id=7)
    board = service.start_draft(**league, requester_discord_id=7, platform="web")
    assert board.league.draft_platform == "web"
    args = dict(**league, discord_user_id=board.next_manager.discord_user_id, asset_type="player")
    with pytest.raises(service.FantasyServiceError, match="site Fantasy"):
        service.pick_asset(**args, asset_name="LEC0TOP")
    management.manage(**owner, action="pause")
    with pytest.raises(service.FantasyServiceError, match="pause"):
        service.pick_asset(**args, asset_name="LEC0TOP", platform="web")
    management.manage(**owner, action="reprendre")
    (notice,) = events.take_notices()
    assert f"https://fantasy.example.org/ligues/{board.league.league_id}/draft" in notice.body
    with pytest.raises(service.FantasyServiceError, match="draft a changé"):
        service.pick_asset(**args, asset_name="LEC0TOP", platform="web", expected_draft_id=board.draft_id + 1)
    service.pick_asset(
        **args, asset_name="LEC0TOP", platform="web", expected_draft_id=board.draft_id, expected_pick=1
    )
    # L'autre manager joue deux fois de suite dans une draft en serpent.
    current = service.get_draft_board(**league).next_manager.discord_user_id
    planning.preference(**league, discord_user_id=current, action="ajouter", name="LCS1MID")
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.draft SET pick_deadline=clock_timestamp()"))
    events.advance_turns()
    board = service.get_draft_board(**league)
    assert [p.asset_name for p in board.picks] == ["LEC0TOP", "LCS1MID"]
    assert board.next_manager.discord_user_id == current
    with pytest.raises(service.FantasyServiceError, match="tour est terminé"):
        service.pick_asset(
            **league, discord_user_id=current, asset_type="player", asset_name="LEC1TOP",
            platform="web", expected_pick=2,
        )
    management.manage(**owner, action="annuler")
    board = service.start_draft(**league, requester_discord_id=7)
    assert board.league.draft_platform == "discord"
    args = dict(**league, discord_user_id=board.next_manager.discord_user_id, asset_type="player")
    with pytest.raises(service.FantasyServiceError, match="/fantasy draft_pick"):
        service.pick_asset(**args, asset_name="LEC0TOP", platform="web")
    assert service.pick_asset(**args, asset_name="LEC0TOP").pick.overall_pick == 1


@postgres
def test_reschedule_same_time_and_launch_on_web(engine, league):
    args = dict(**league, discord_user_id=7, date="12/01/2090 18:00")
    planning.schedule(**args)
    for notice in events.take_notices():
        events.delivered(notice)
    planning.schedule(**args, platform="web", seconds=90)
    service.join_league(**league, discord_user_id=8)
    notices = events.take_notices()
    assert {n.private_user for n in notices} == {None, 7, 8}
    assert all(n.channel_id == 123 and "site Fantasy" in n.body for n in notices)
    with pytest.raises(service.FantasyServiceError, match="programmation"):
        service.start_draft(**league, requester_discord_id=7)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.league SET draft_at=now()-interval '1 minute'"))
    events.advance_turns()
    board = service.get_draft_board(**league)
    assert board.draft_status == "active" and board.league.draft_at is None
    assert board.league.draft_platform == "web" and board.league.draft_seconds == 90
    with engine.connect() as conn:
        assert conn.execute(text("SELECT pick_seconds FROM fantasy.draft")).scalar_one() == 90


@postgres
def test_migration_preserves_existing_draft_on_discord(engine, league):
    service.join_league(**league, discord_user_id=8)
    before = service.start_draft(**league, requester_discord_id=7)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE fantasy.league DROP COLUMN draft_platform"))
        conn.execute(text("DELETE FROM fantasy.operation_version WHERE version=5"))
    database.prepare_season()
    database.prepare_season()
    assert service.get_draft_board(**league) == before
