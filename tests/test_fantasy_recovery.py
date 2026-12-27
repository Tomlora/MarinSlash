"""Reprise du calendrier et des résultats sans accès HTTP ni base du bot."""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import interactions
import pytest
from sqlalchemy import text

from cogs.fantasy_admin import FantasyAdmin
from fonctions.fantasy import automation, calendar, events, service, trades
from fonctions.fantasy.models import Competition
from fonctions.fantasy.providers import season as provider
from fonctions.fantasy.providers.base import ProviderMatch
from fonctions.fantasy.standings import finalize, standings
import test_fantasy_postgres as fixtures


engine = fixtures.engine
drafted = fixtures.drafted
postgres = pytest.mark.skipif(not fixtures.URL, reason="PostgreSQL fantasy_test non configuré")


def _worker(destination):
    worker = object.__new__(FantasyAdmin)
    bot = SimpleNamespace(
        fetch_channel=AsyncMock(return_value=destination), fetch_user=AsyncMock(return_value=destination)
    )
    FantasyAdmin.__init__(worker, bot)
    return worker


def _enqueue(engine, user=None):
    service.create_league(guild_id=1, owner_discord_id=7, name="Test")
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.league SET channel_id=123"))
        conn.execute(text("""
            INSERT INTO fantasy.notice (season_id,event_key,channel_id,private_user,body,expires_at)
            SELECT id,'alert:test',123,:user,'Rappel',now()+interval '1 day' FROM fantasy.season
        """), dict(user=user))


def _notice(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM fantasy.notice WHERE event_key='alert:test'")).one()


def _due(engine):
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.notice SET next_attempt=now()"))


@postgres
@pytest.mark.parametrize("user", [None, 7])
def test_discord_refusal_then_restart_and_recovery(engine, user):
    _enqueue(engine, user)
    refused = interactions.errors.Forbidden(SimpleNamespace(status=403, reason="contenu privé"))
    dest = SimpleNamespace(
        guild=SimpleNamespace(id=1),
        send=AsyncMock(side_effect=[refused, TimeoutError("contenu privé"), SimpleNamespace(id=456)]),
    )
    for i, error in enumerate(("forbidden", "TimeoutError"), start=1):
        worker = _worker(dest)
        asyncio.run(worker.process_notices())
        (worker.bot.fetch_user if user else worker.bot.fetch_channel).assert_awaited_once_with(user or 123)
        row = _notice(engine)
        assert row.attempt_count == i and row.last_error == error
        assert row.delivered_at is None and row.message_id is None
        assert row.next_attempt - row.failed_at == timedelta(minutes=2 ** i)
        assert not events.take_notices()
        _due(engine)
    asyncio.run(_worker(dest).process_notices())
    row = _notice(engine)
    assert row.attempt_count == 3 and row.message_id == 456 and row.delivered_at
    assert row.last_error is None and row.failed_at is None and not events.take_notices()
    assert len({call.kwargs["nonce"] for call in dest.send.await_args_list}) == 1
    assert all(call.kwargs["enforce_nonce"] for call in dest.send.await_args_list)


@postgres
def test_notice_lease_and_expiration(engine):
    _enqueue(engine)
    (first,) = events.take_notices()
    assert not events.take_notices()
    _due(engine)  # arrêt avant confirmation puis reprise du bail
    (second,) = events.take_notices()
    assert not events.still_pending(first) and events.still_pending(second)
    events.delivered(first, 111)
    events.failed(first, "forbidden")
    row = _notice(engine)
    assert row.delivered_at is None and row.last_error is None and row.next_attempt == second.next_attempt
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.notice SET expires_at=now()+interval '1 minute'"))
    events.failed(second, "forbidden")
    row = _notice(engine)
    assert row.next_attempt == row.expires_at and row.delivered_at is None
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.notice SET expires_at=now(),next_attempt=now()"))
    assert not events.take_notices()
    assert _notice(engine).last_error == "forbidden"


@postgres
def test_notice_wrong_guild_and_destination_removed(engine):
    _enqueue(engine)
    dest = SimpleNamespace(guild=SimpleNamespace(id=2), send=AsyncMock())
    asyncio.run(_worker(dest).process_notices())
    assert _notice(engine).last_error == "unavailable"
    _due(engine)
    (notice,) = events.take_notices()
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.league SET channel_id=NULL"))
    dest.guild.id = 1
    asyncio.run(_worker(dest).deliver_notice(notice))
    dest.send.assert_not_awaited()
    assert _notice(engine).delivered_at is None


@postgres
def test_private_offer_sent_once_during_open_window_only(engine, drafted):
    keys, *_ = drafted
    args = dict(**keys, discord_user_id=7, recipient=8, offered="LEC0TOP", requested="LEC1TOP")
    first = trades.propose(**args)
    dest = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=123)))
    worker = _worker(dest)
    asyncio.run(worker.process_notices())
    worker.bot.fetch_user.assert_awaited_once_with(8)
    worker.bot.fetch_channel.assert_not_awaited()
    dest.send.assert_awaited_once()
    assert f"offre:{first.id}" in dest.send.await_args.kwargs["content"]
    assert not events.take_notices()
    trades.resolve(**keys, discord_user_id=8, trade_id=first.id, action="declined")
    offer = trades.propose(**args)
    (notice,) = events.take_notices()
    assert notice.private_user == 8 and notice.expires_at == offer.deadline
    assert notice.event_key == f"offer:{offer.id}" and "/fantasy echange accepter" in notice.body
    trades.resolve(**keys, discord_user_id=7, trade_id=offer.id, action="cancelled")
    assert not events.still_pending(notice)
    _due(engine)
    assert not events.take_notices()
    trades.propose(**args)
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.play_week SET locks_at=now()"))
    assert not events.take_notices()


@postgres
def test_backup_moved_to_next_week_keeps_other_series_and_first_lock(engine):
    at = calendar.START + timedelta(days=14)
    original = ProviderMatch("riot:1", Competition.LEC, "Winter", at, "A", "B")
    other = replace(original, external_id="riot:2", team1_external_id="C")
    calendar.store_schedule([original, other])
    moved = replace(original, external_id="main", tournament="LEC 2027 Winter", scheduled_at_utc=at + timedelta(days=7),
                    team1_external_id="b", team2_external_id="A")
    calendar.store_schedule([moved])
    calendar.store_schedule([original])  # Nouvelle indisponibilité de Leaguepedia.
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT external_id FROM fantasy.match_schedule WHERE status<>'cancelled' ORDER BY external_id
        """)).scalars().all()
        assert rows == ["main", "riot:2"]
        assert conn.scalar(text("SELECT min(locks_at) FROM fantasy.play_week")) == at


@postgres
def test_partial_schedule_keeps_unrelated_backup_inside_published_window(engine):
    at = calendar.START + timedelta(days=14)
    original = ProviderMatch("riot:1", Competition.LEC, "Winter", at, "A", "B")
    calendar.store_schedule([original])
    calendar.store_schedule([
        replace(original, external_id="before", scheduled_at_utc=at - timedelta(days=7), team1_external_id="C"),
        replace(original, external_id="after", scheduled_at_utc=at + timedelta(days=7), tournament="Spring"),
    ])
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM fantasy.match_schedule WHERE external_id='riot:1'")) == "scheduled"


@postgres
def test_partial_schedule_does_not_consume_return_leg_on_retry(engine):
    at = calendar.START + timedelta(days=14)
    original = ProviderMatch("riot:1", Competition.LEC, "Winter", at, "A", "B")
    rematch = replace(original, external_id="riot:2", scheduled_at_utc=at + timedelta(days=14))
    calendar.store_schedule([original, rematch])
    for _ in range(2):
        calendar.store_schedule([replace(original, external_id="main")])
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT external_id, status FROM fantasy.match_schedule")).all()
    assert dict(rows) == {"riot:1": "cancelled", "riot:2": "scheduled", "main": "scheduled"}


@postgres
def test_same_week_rematch_waits_for_both_primary_series(engine):
    at = calendar.START + timedelta(days=14)
    original = ProviderMatch("riot:1", Competition.LEC, "Winter", at, "A", "B")
    rematch = replace(original, external_id="riot:2", scheduled_at_utc=at + timedelta(days=1))
    calendar.store_schedule([original, rematch])
    for game, expected in ((original, 2), (rematch, 0)):
        calendar.store_schedule([replace(game, external_id="main-" + game.external_id)])
        with engine.connect() as conn:
            assert conn.scalar(text("""
                SELECT count(*) FROM fantasy.match_schedule
                WHERE external_id LIKE 'riot:%' AND status='scheduled'
            """)) == expected


@postgres
@pytest.mark.parametrize("status", ["scheduled", "live", "completed"])
def test_monitor_unmatched_backup_once_after_primary_returns(engine, drafted, status):
    events.set_monitor(1, 100)
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE fantasy.schedule_coverage SET window_start=now()-interval '2 days',
                source=CASE WHEN competition_code='LEC' THEN 'Leaguepedia' ELSE 'LoL Esports' END
        """))
        conn.execute(text("""
            INSERT INTO fantasy.match_schedule (external_id, competition_code, scheduled_at_utc, status)
            VALUES ('riot:1', 'LEC', now()-interval '13 hours', :status),
                   ('riot:2', 'LEC', now()+interval '1 hour', 'scheduled'),
                   ('riot:3', 'LEC', now()-interval '13 hours', 'cancelled'),
                   ('riot:4', 'LCS', now()-interval '13 hours', 'scheduled'),
                   ('riot:5', 'LEC', now()-interval '11 hours', 'live')
        """), dict(status=status))
    events.monitor()
    events.monitor()
    (notice,) = events.take_notices()
    assert notice.channel_id == 100
    assert "1 série(s) de secours" in notice.body and "LEC riot:1" in notice.body
    assert "série(s) en attente" not in notice.body


def _mock_games(monkeypatch, start):
    entries, pages = [], {}
    for number in (1, 2):
        key = f"EUW1_{number}"
        teams, participants = [], []
        for side in (1, 2):
            objectives = {o: dict(kills=1, first=side == 1) for o in ("baron", "tower", "dragon", "champion")}
            teams.append(dict(teamId=side * 100, win=side == 1, objectives=objectives))
            for i, role in enumerate(("TOP", "JUNGLE", "MID", "ADC", "SUPPORT")):
                row = dict(
                    RiotPlatformGameId=key, MatchId="first", Num=number, Team1="LFL0", Team2="LFL1",
                    GameId=f"game-{number}", Player=f"LFL{side - 1}{role}", Side=str(side),
                    Role=role, Champion=f"C{i}",
                )
                entries.append({"title": row})
                participants.append(dict(
                    teamId=side * 100, championName=f"C{i}", kills=0, deaths=0, assists=0,
                    totalMinionsKilled=2, neutralMinionsKilled=1, tripleKills=0, quadraKills=0, pentaKills=0,
                ))
        # L'arrondi à la milliseconde ne doit pas faire passer le match avant la draft.
        timestamp = int(start.timestamp() * 1000) + 1
        data = dict(
            gameId=number, participants=participants, teams=teams, endOfGameResult="GameComplete",
            gameStartTimestamp=timestamp, gameEndTimestamp=timestamp + 1700000, gameDuration=1700,
        )
        pages[key] = dict(title="V5 data:" + key, revisions=[{"slots": {"main": {"*": json.dumps(data)}}}])
    monkeypatch.setattr(provider, "cargo", AsyncMock(return_value=entries))
    monkeypatch.setattr(provider, "request_json", AsyncMock(return_value={"query": {"pages": pages}}))
    return entries, pages


@pytest.mark.parametrize("error", ["no_title", "no_page", "no_champion", "bad_champion"])
def test_isolated_v5_error(monkeypatch, error):
    entries, pages = _mock_games(monkeypatch, calendar.START)
    if error == "no_title":
        del pages["EUW1_2"]["title"]
    elif error == "no_page":
        del pages["EUW1_2"]
    else:
        entries[-1]["title"]["Champion"] = None if error == "no_champion" else "unexpected"
    rejected = []
    games = asyncio.run(provider.fetch_games({"first": Competition.LFL}, rejected=rejected))
    assert [g.game_number for g in games] == [1]
    issue, = rejected
    assert issue["key"] == "game-2" and issue["series"] == "first" and issue["reason"]


@postgres
def test_rejected_page_rotates_and_is_cleared_on_retry(engine, drafted, monkeypatch):
    _, _, token, first, _ = drafted
    calendar.store_schedule([replace(first, scheduled_at_utc=token, status="completed", games_expected=2)])
    entries, _ = _mock_games(monkeypatch, token)
    entries[-1]["title"]["Champion"] = None
    asyncio.run(automation.run_job("results"))
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT game_number FROM fantasy.game")) == 1
        assert conn.scalar(text("SELECT checked_at FROM fantasy.match_schedule WHERE external_id='first'"))
        issue = conn.execute(text("SELECT external_id, series, reason FROM fantasy.result_issue")).one()
        assert tuple(issue) == ("game-2", "first", "Champion manquant")
    entries[-1]["title"]["Champion"] = "C4"
    asyncio.run(automation.run_job("results"))
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM fantasy.game")) == 2
        assert conn.scalar(text("SELECT count(*) FROM fantasy.result_issue")) == 0


@postgres
@pytest.mark.parametrize("change", [{"status": "cancelled"}, {"games_expected": 3}])
def test_reopen_requires_recalculable_round(engine, drafted, monkeypatch, change):
    keys, _, token, first, _ = drafted
    mine = dict(**keys, discord_user_id=7)
    only = replace(first, scheduled_at_utc=token, status="completed", games_expected=2)
    calendar.store_schedule([only])
    with engine.begin() as conn:
        conn.execute(text("UPDATE fantasy.match_schedule SET status='cancelled' WHERE external_id<>'first'"))
        conn.execute(text("UPDATE fantasy.play_week SET ends_at=clock_timestamp()"))
    _mock_games(monkeypatch, token)
    asyncio.run(automation.run_job("results"))
    events.review_league(**keys)
    frozen = standings(**mine)
    assert frozen.rounds[0][0].closed
    calendar.store_schedule([replace(only, **change)])
    with pytest.raises(service.FantasyServiceError, match="Calendrier modifié|Réouverture impossible"):
        finalize(**mine, action="rouvrir", number=1)
    assert standings(**mine) == frozen
