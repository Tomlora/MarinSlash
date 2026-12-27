import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import interactions
import pytest

from fonctions.fantasy import automation
from fonctions.fantasy.calendar import Calendar
from fonctions.fantasy.display import calendar_text, deadline_text
from fonctions.fantasy.lineups import substitute
from fonctions.fantasy.locks import ScheduledMatch, locked_competitions, week_bounds
from fonctions.fantasy.models import Competition, PlayerAsset, PlayerRole, TeamAsset
from fonctions.fantasy.providers.backup import parse_events
from fonctions.fantasy.providers.leaguepedia import LEAGUE_NAMES, LeaguepediaProviderError
from fonctions.fantasy.providers.season import parse_game, parse_schedule
from fonctions.fantasy.roster import choose_initial_roster
from fonctions.fantasy.service import FantasyServiceError
from fonctions.fantasy.standings import aggregate
from fonctions.fantasy.sync import FantasySyncError, _validate_snapshot

UTC = timezone.utc
WED = datetime(2027, 1, 27, 17, tzinfo=UTC)


def test_corrected_card_edits_existing_message(monkeypatch):
    from cogs.fantasy_admin import FantasyAdmin
    from fonctions.fantasy import demo, events

    board, _, _ = demo.simulate()
    monkeypatch.setattr(events, "recap_details", lambda notice: (board, 1, 123))
    message = SimpleNamespace(edit=AsyncMock())
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=message), send=AsyncMock())
    notice = SimpleNamespace(event_key="revision:1:34", body="Correction", guild_id=1)
    bot = SimpleNamespace(cache=SimpleNamespace(get_member=lambda guild, user: None))
    result = asyncio.run(FantasyAdmin.publish(SimpleNamespace(bot=bot), notice, channel, []))
    assert result == message and message.edit.await_args.kwargs["file"].file_name.endswith(".png")
    channel.send.assert_not_awaited()


def test_equal_duels_despite_different_byes():
    from fonctions.fantasy.standings import duel_table, tie_break

    week = SimpleNamespace(closed=True)
    table = duel_table(
        [1, 2, 3], [(week, [((1, 10), (2, 10)), ((3, 10),)]), (week, [((2, 10), (3, 10)), ((1, 10),)])]
    )
    assert len({tie_break(r) for _, r in table}) == 1


def test_advanced_views_ignore_open_rounds_and_byes():
    from fonctions.fantasy import advisor, analysis, demo
    from fonctions.fantasy.standings import closed_duels

    board, _, _ = demo.simulate(3, 7)
    last, pairs = board.rounds[-1]
    board.rounds[-1] = replace(last, closed=False), pairs
    assert len(closed_duels(board)) == 6
    assert "5 dernières" in analysis.power_ranking(board)
    assert "provisoire" in analysis.live(board, 1, None)
    assert "exempt" in analysis.live(board, 1, None)
    with pytest.raises(FantasyServiceError):
        analysis.live(board, 1, 8)
    history = [{"duels": [((8, 1), (7, 4))]}, {"champions": [7]}]
    result = analysis.rivalries(history, [((7, 6), (8, 6))], 1)
    assert "1 / 1 / 0" in result and "+3.00" in result and "sans détail" in result
    assert advisor.project([10, 4], 3, "classic_sum") == 21
    assert advisor.project([10, 4], 3, "normalized") == 7
    assert advisor.project([10], 0, "normalized") == 0
    assert advisor.project([], 3, "classic_sum") == 0


def test_career_views_pagination_and_shared_titles():
    from fonctions.fantasy import analysis

    summary = {"totals": [(i, 42) for i in range(12)], "champions": [0, 1]}
    assert "page 1/2" in analysis.hall_of_fame([summary], 1)
    assert "2 titre(s)" in analysis.hall_of_fame([summary, summary], 1)
    assert "<@11>" in analysis.hall_of_fame([summary], 2)
    with pytest.raises(FantasyServiceError):
        analysis.hall_of_fame([summary], 3)
    assert len(analysis.rivalries([], [((1, 4), (i, 5)) for i in range(2, 31)], 2)) < 1990


def test_advisor_uses_next_published_week_after_lock(monkeypatch):
    from fonctions.fantasy import advisor

    next_match = WED + timedelta(weeks=3)
    closed = Calendar(WED, *week_bounds(WED), WED, WED, (object(),), {}, next_match)
    upcoming = Calendar(WED, *week_bounds(next_match), next_match, WED, (object(),), {}, None)
    def calendar_for(conn, *, offset):
        assert offset == 3
        return upcoming

    monkeypatch.setattr(advisor.calendar, "read_calendar", calendar_for)
    assert advisor._target_week(None, closed) == upcoming
    with pytest.raises(FantasyServiceError, match="Aucune prochaine semaine"):
        advisor._target_week(None, replace(closed, next_lock=None))


def test_draft_review_credits_the_drafter_after_trades():
    from fonctions.fantasy.analysis import draft_review

    picks = [
        SimpleNamespace(manager_id=1, overall_pick=10, name="Orion", role="TOP", round_number=5),
        SimpleNamespace(manager_id=2, overall_pick=1, name="Aster", role="TOP", round_number=1),
    ]
    week = SimpleNamespace(closed=True, data={"1": [{"pick": 1, "score": 2}], "2": [{"pick": 10, "score": 9}]})
    board = SimpleNamespace(name="Test", users={1: 7, 2: 8}, rounds=[(week, [])])
    body = draft_review(board, picks)
    assert "<@7> · **10.0/10**" in body
    assert "Orion · <@7> · +7.00" in body


@pytest.mark.parametrize("count", range(2, 9))
def test_demo_cards_and_forecast(count):
    from fonctions.fantasy import demo, cards, forecast

    board, names, body = demo.simulate(count, 10)
    assert len(board.rounds) == 10 and "Coach" in body
    assert cards.results(board, 10, names).startswith(b"\x89PNG")
    assert cards.composition(board.name, names[1], board.rounds[0][0].data["1"]).startswith(b"\x89PNG")
    for a, b, p, n in forecast.predictions(board):
        assert n == 5 and (p is None or 0 < p < 100)
    assert "insuffisant" in forecast.forecast_text(replace(board, rounds=[]))


def test_one_deadline_for_all_leagues_even_after_midnight_in_paris():
    matches = [
        ScheduledMatch(Competition.LEC, WED - timedelta(days=1), "cancelled"),
        ScheduledMatch(Competition.LFL, WED),
        ScheduledMatch(Competition.LCS, WED + timedelta(days=4)),
    ]
    assert not locked_competitions(matches, WED - timedelta(microseconds=1))
    assert locked_competitions(matches, WED) == set(Competition)
    monday = datetime(2027, 2, 1, 7, 59, tzinfo=UTC)
    assert locked_competitions(matches, monday) == set(Competition)
    assert not locked_competitions(matches, monday + timedelta(minutes=1))
    assert locked_competitions([replace(matches[1], status="live")], WED - timedelta(minutes=1))
    with pytest.raises(ValueError):
        locked_competitions([ScheduledMatch(Competition.LEC, WED.replace(tzinfo=None))], WED)


@pytest.mark.parametrize("month,day,hours", [(3, 28, 167), (10, 31, 169)])
def test_paris_dst(month, day, hours):
    start, end = week_bounds(datetime(2027, month, day, tzinfo=UTC))
    assert end - start == timedelta(hours=hours)


def test_schedule_filters_qualifiers_no_time_and_old_year():
    row = dict(
        Name="LCS 2027 Lock-In",
        League="League of Legends Championship Series",
        StartUTC="2027-01-23 23:00:00",
        HasTime="1",
        IsQualifier="0",
        MatchId="a",
        Team1Score="2",
        Team2Score="1",
        BestOf="3",
        Winner="1",
    )
    rows = [
        row,
        dict(row, HasTime="0"),
        dict(row, IsQualifier="1"),
        dict(row, StartUTC="2026-02-01 10:00:00"),
        dict(row, Name="LCS 2027 Promotion"),
    ]
    (result,) = parse_schedule([{"title": r} for r in rows])
    assert result.competition == Competition.LCS and result.status == "completed"
    assert result.games_expected == result.best_of == 3
    assert result.scheduled_at_utc.tzinfo == UTC
    with pytest.raises(LeaguepediaProviderError):
        parse_schedule([{"title": row}] * 2)
    assert LEAGUE_NAMES[Competition.LCS] == row["League"]
    with pytest.raises(FantasySyncError):
        _validate_snapshot([], [])


def test_bench_must_preserve_second_competition():
    roles = list(PlayerRole) + [PlayerRole.TOP, PlayerRole.MID, PlayerRole.JUNGLE]
    players = [
        PlayerAsset(i, str(i), r, Competition.LCS if i == 0 else Competition.LEC) for i, r in enumerate(roles)
    ]
    entries = choose_initial_roster(players, TeamAsset(1, "X", Competition.LFL))
    with pytest.raises(FantasyServiceError, match="deux championnats"):
        substitute(entries, "5")
    with pytest.raises(FantasyServiceError, match="banc"):
        substitute(entries, "1")
    result, old, new = substitute(entries, "6")
    assert old.role == new.role == PlayerRole.MID and result != entries


def test_v5_full_stats_distinct_champions_per_side():
    rows, participants, teams = [], [], []
    for side in (1, 2):
        objectives = {
            obj: {"kills": side, "first": side == 1} for obj in ["tower", "baron", "dragon", "champion"]
        }
        teams.append(dict(teamId=side * 100, win=side == 1, objectives=objectives))
        for i in range(5):
            rows.append(
                dict(
                    GameId="abc",
                    MatchId="series",
                    Num="1",
                    Team1="a",
                    Team2="b",
                    Player=f"p{side}{i}",
                    Side=str(side),
                    Role="Top",
                    Champion=f"C {i}",
                )
            )
            participants.append(
                dict(
                    teamId=side * 100,
                    championName=f"C{i}",
                    kills=11,
                    deaths=3,
                    assists=5,
                    totalMinionsKilled=123,
                    neutralMinionsKilled=2,
                    tripleKills=2,
                    quadraKills=1,
                    pentaKills=0,
                )
            )
    data = dict(
        endOfGameResult="GameComplete",
        gameDuration=1700,
        gameStartTimestamp=0,
        gameEndTimestamp=1700000,
        teams=teams,
        participants=participants[::-1],
    )
    game = parse_game(rows, data, Competition.LFL)
    assert game.player_stats[0].player_external_id == "p24"
    assert game.player_stats[0].cs == 125 and game.player_stats[0].quadra_kills == 1
    assert game.team_stats[0].first_blood and game.duration_seconds == 1700
    with pytest.raises(ValueError):
        parse_game(rows[:-1], data, Competition.LFL)


def test_aggregation_preserves_point_values():
    slots = {"TOP": [5, 10, 15], "TEAM": [7], "ADC": [-2, 0]}
    assert aggregate(slots, "classic_sum") == 35
    assert aggregate(slots, "normalized") == 16


def test_refresh_isolates_failed_schedule(monkeypatch):
    done = []

    async def run(kind):
        if kind == "schedule":
            raise LeaguepediaProviderError("indisponible")
        return "ok"

    monkeypatch.setattr(automation, "prepare_season", lambda: None)
    monkeypatch.setattr(automation, "expire_offers", lambda: None)
    monkeypatch.setattr(automation, "claim", lambda *args: 1)
    monkeypatch.setattr(automation, "finish", lambda k, t, e: done.append((k, e)))
    monkeypatch.setattr(automation, "run_job", run)
    asyncio.run(automation.refresh())
    assert done == [("schedule", "indisponible"), ("results", None), ("pool", None)]


def test_backup_only_uses_dated_main_events():
    event = {
        "__typename": "EventMatch",
        "id": "a",
        "league": {"slug": "lec"},
        "tournament": {"name": "Winter"},
        "startTime": "2027-01-27T17:00:00Z",
        "state": "unstarted",
        "matchTeams": [{"name": "A"}, {"name": "B"}],
        "match": {"strategy": {"count": 3}},
    }
    html = (
        "<script>"
        + json.dumps(
            [
                event,
                event,
                dict(event, id="b", league={"slug": "lcs"}),
                dict(event, id="c", tournament={"name": "Qualifier"}),
                dict(event, id="d", startTime=None),
                dict(event, id="e", startTime="2026-01-27T17:00:00Z"),
            ]
        )
        + "</script>"
    )
    (match,) = parse_events(html, {Competition.LEC})
    assert (match.external_id, match.scheduled_at_utc, match.best_of) == ("riot:a", WED, 3)


def test_discord_commands_and_calendar(monkeypatch):
    import cogs.fantasy_lol as cog
    import cogs.fantasy_admin as admin

    bot = interactions.Client()
    cog.setup(bot)
    admin.setup(bot)
    assert {"fantasy remplacer", "fantasy calendrier", "fantasy classement", "fantasy roster"} <= {
        c.resolved_name for c in bot.application_commands
    }
    commands = {c.resolved_name: c for c in bot.application_commands}
    assert {
        f"fantasy echange {name}" for name in ("proposer", "accepter", "refuser", "annuler", "liste")
    } <= commands.keys()
    assert {
        f"fantasy {key}"
        for key in (
            "accueil",
            "marche",
            "recruter",
            "joueur",
            "bilan",
            "quitter",
            "gestion draft",
            "gestion saison",
            "gestion manager",
            "gestion salon",
            "gestion corriger",
            "gestion ligue",
            "gestion programmer",
            "club carte",
            "club plan",
            "club demo",
            "club favoris",
        )
    } <= commands.keys()
    assert {"nom", "comparer"} <= commands["fantasy joueur"].autocomplete_callbacks.keys()
    assert {"fantasy_reprise", "fantasy_alertes"} <= commands.keys()
    assert len(cog.panel.PAGES) <= 25
    choices = next(o for o in commands["fantasy bilan"].options if str(o.name) == "vue").choices
    assert {"direct", "forme", "assistant", "draft", "rivalites", "palmares"} <= {c.value for c in choices}
    check_trade_commands(commands, monkeypatch, cog)
    cal = Calendar(WED, *week_bounds(WED), None, None, (), {}, None)
    assert "suspendus" in deadline_text(cal)
    assert "Aucun horaire" in deadline_text(replace(cal, now=cal.start - timedelta(days=1)))
    assert "figée" in deadline_text(replace(cal, deadline=WED))
    context = SimpleNamespace(defer=AsyncMock(), send=AsyncMock())
    monkeypatch.setattr(cog, "get_calendar", lambda: cal)
    asyncio.run(cog.FantasyLoL.fantasy_status.callback(context))
    context.send.assert_awaited_once_with(calendar_text(cal, compact=True), ephemeral=True)
    matches = tuple(
        SimpleNamespace(
            competition_code=c.value,
            scheduled_at_utc=cal.start + timedelta(days=i),
            status="scheduled",
            team1_label="A" * 60,
            team2_label="B" * 60,
            games=0,
            best_of=3,
        )
        for c in Competition
        for i in range(7)
    )
    assert len(calendar_text(replace(cal, matches=matches, refreshed=WED, deadline=WED))) <= 2000


def check_trade_commands(commands, monkeypatch, cog):
    manager = SimpleNamespace(id=8, send=AsyncMock())
    ctx = SimpleNamespace(
        author_id=7,
        guild_id=1,
        defer=AsyncMock(),
        send=AsyncMock(),
        kwargs={"league_id": 42, "manager": manager, "donne": "j:1"},
        focussed_option=SimpleNamespace(name="recois"),
        input_text="",
    )
    monkeypatch.setattr(
        cog.trades,
        "asset_choices",
        lambda **kw: [{"name": "Joueur", "value": "j:2"}, {"name": "Équipe", "value": "e:2"}],
    )
    propose = commands["fantasy echange proposer"]
    asyncio.run(propose.autocomplete_callbacks["recois"](ctx))
    ctx.send.assert_awaited_once_with([{"name": "Joueur", "value": "j:2"}])
    ctx.send.reset_mock()
    simulate = commands["fantasy echange simuler"]
    assert {"donne", "recois"} <= simulate.autocomplete_callbacks.keys()
    monkeypatch.setattr(cog.advisor, "simulate", lambda **kw: "Simulation privée")
    asyncio.run(simulate.callback(ctx, 42, manager, "j:1", "j:2"))
    assert ctx.send.call_args.kwargs["ephemeral"]
    manager.send.assert_not_awaited()
    ctx.send.reset_mock()
    monkeypatch.setattr(cog.trades, "propose", lambda **kw: cog.trades.Offer(33, "A", "B", WED))
    asyncio.run(propose.callback(ctx, 42, manager, "j:1", "j:2"))
    manager.send.assert_not_awaited()  # le MP est réservé à la file persistante
    assert "Offre nº 33" in ctx.send.call_args.args[0] and "en attente" in ctx.send.call_args.args[0]
    assert ctx.send.call_args.kwargs["ephemeral"]
    monkeypatch.setattr(
        cog.trades,
        "list_trades",
        lambda **kw: [
            SimpleNamespace(id=33, sender=7, offered="A", requested="B"),
            SimpleNamespace(id=34, sender=8, offered="C", requested="D"),
        ],
    )
    for name, expected in (("annuler", 33), ("accepter", 34), ("refuser", 34)):
        ctx.command = commands[f"fantasy echange {name}"]
        asyncio.run(ctx.command.autocomplete_callbacks["offre"](ctx))
        assert [o["value"] for o in ctx.send.call_args.args[0]] == [expected]
