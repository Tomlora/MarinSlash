"""Quatre managers web et quatre managers Discord dans la même saison PostgreSQL."""

from datetime import timedelta

import pytest

from fantasy_web import actions
from fonctions.fantasy import automation, calendar, events, service, trades
from fonctions.fantasy.draft import draft_turns
from fonctions.fantasy.lineups import get_lineup
from fonctions.fantasy.locks import week_bounds
from fonctions.fantasy.models import Competition, PlayerRole, RosterSlot
from fonctions.fantasy.providers.base import ProviderMatch, ProviderPlayer, ProviderTeam
import test_fantasy_postgres as fixtures


engine = fixtures.engine
pytestmark = pytest.mark.skipif(not fixtures.URL, reason="PostgreSQL fantasy_test non configuré")


def _draft(web, discord):
    managers = web + discord
    teams = [ProviderTeam(f"{c.value}{u}", f"{c.value}{u}", None, c) for c in Competition for u in managers]
    fixtures._import_pool(
        teams,
        [
            ProviderPlayer(t.name + r.value, t.name + r.value, r, t.name, t.competition)
            for t in teams for r in PlayerRole
        ],
    )
    owner = discord[0]
    league = service.create_league(guild_id=1, owner_discord_id=owner, name="Mixte")
    keys = dict(guild_id=1, league_id=league.league_id)
    for user in discord[1:]:
        service.join_league(**keys, discord_user_id=user)
    for user in web:
        actions.enter(1, user, dict(action="rejoindre", league_id=str(league.league_id)))

    board = service.start_draft(**keys, requester_discord_id=owner)
    assert board.league.draft_platform == "discord"
    with pytest.raises(service.FantasyServiceError, match="Discord"):
        actions.draft(
            dict(**keys, discord_user_id=board.next_manager.discord_user_id),
            dict(action="choisir", kind="player", name=f"LEC{owner}TOP", draft_id=str(board.draft_id), pick="1"),
        )
    # Suivre le tirage au sort sans relire tout le tableau entre les 72 choix.
    users = {m.manager_id: m.discord_user_id for m in board.league.managers}
    for turn in draft_turns(list(users)):
        user = users[turn.manager_id]
        picks = (
            f"LEC{user}TOP", f"LFL{user}MID", f"LEC{user}ADC", f"LCS{user}SUPPORT", f"LCS{user}JUNGLE",
            f"LFL{user}TOP", f"LCS{user}MID", f"LFL{user}ADC", f"LEC{user}",
        )
        service.pick_asset(
            **keys, discord_user_id=user, asset_name=picks[turn.round_number - 1],
            asset_type="team" if turn.round_number == 9 else "player",
        )
    final = service.get_draft_board(**keys, viewer=owner)
    assert final.draft_id == board.draft_id and final.completed_picks == 72
    assert final.league.status == "active"
    return keys


def _open_week(monkeypatch):
    token = automation.claim("schedule", False)
    automation.finish("schedule", token, None)
    start, end = week_bounds(token)
    monkeypatch.setattr(calendar, "START", start)
    monkeypatch.setattr(calendar, "END", end)
    calendar.store_schedule([
        ProviderMatch(c.value, c, "Winter", end - timedelta(seconds=1), f"{c.value}101", f"{c.value}102")
        for c in Competition
    ])


def test_four_web_four_discord_share_rosters_and_offers(engine, monkeypatch):
    monkeypatch.setenv("FANTASY_WEB_URL", "https://fantasy.example.org/")
    monkeypatch.setenv("FANTASY_WEB_GUILDS", "2, 1")
    web, discord = (101, 102, 103, 104), (105, 106, 107, 108)
    keys = _draft(web, discord)
    _open_week(monkeypatch)
    url = f"https://fantasy.example.org/ligues/{keys['league_id']}/echanges"

    # Chaque binôme échange les deux TOP du banc, puis chacun titularise sa recrue.
    for index, (w, d) in enumerate(zip(web, discord)):
        site = dict(**keys, discord_user_id=w)
        bot = dict(**keys, discord_user_id=d)
        web_player, discord_player = f"LFL{w}TOP", f"LFL{d}TOP"
        from_web = index % 2 == 0
        if from_web:
            actions.play(
                site, dict(action="proposer", recipient=str(d), offered=web_player, requested=discord_player)
            )
        else:
            trades.propose(**bot, recipient=w, offered=discord_player, requested=web_player)

        (offer,) = trades.list_trades(**bot)
        assert trades.list_trades(**site) == [offer]
        assert (offer.sender, offer.recipient) == ((w, d) if from_web else (d, w))
        assert not trades.list_trades(**keys, discord_user_id=web[(index + 1) % 4])
        (notice,) = events.take_notices()
        assert notice.private_user == offer.recipient and notice.channel_id == 0
        assert notice.event_key == f"offer:{offer.id}" and events.still_pending(notice)
        assert url in notice.body and "/fantasy echange accepter" in notice.body
        assert web_player in notice.body and discord_player in notice.body
        events.delivered(notice)

        if from_web:
            trades.resolve(**bot, action="accepted", trade_id=offer.id)
        else:
            actions.play(site, dict(action="accepted", trade_id=str(offer.id)))
        assert not trades.list_trades(**bot)
        actions.play(site, dict(action="remplacer", player=discord_player))
        get_lineup(**bot, promote=web_player)
        for viewer, target, expected in ((bot, w, discord_player), (site, d, web_player)):
            lineup = get_lineup(**viewer, target=target)
            assert next(e.player.handle for e in lineup.entries if e.slot == RosterSlot.TOP) == expected

    assert len(trades.list_trades(**keys, discord_user_id=web[0], history=True)) == 4
    assert not events.take_notices()
