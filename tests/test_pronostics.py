"""Calendrier partagé, votes Discord et résultats sur PostgreSQL isolé."""

import asyncio
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import interactions as ui
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from cogs import lol_pronostic as cog
from fonctions import pronostics as pro
from fonctions.fantasy.locks import week_bounds


URL = os.environ.get("PRONOSTICS_TEST_DATABASE_URL")


@pytest.fixture
def db(monkeypatch):
    if not URL:
        pytest.skip("Base pronostics_test absente")
    assert make_url(URL).database == "pronostics_test"
    engine = create_engine(URL)
    with engine.connect() as conn:
        @contextmanager
        def transaction():
            with conn.begin_nested():
                yield conn

        monkeypatch.setattr(pro, "transaction", transaction)
        assert not conn.scalar(text("SELECT to_regnamespace('pronostics')"))
        assert not conn.scalar(text("SELECT to_regnamespace('fantasy')"))
        pro.prepare()
        pro.prepare()
        yield conn
        conn.rollback()
    engine.dispose()


def other(at, **values):
    return dict(title=dict(MatchId="korea", StartUTC=at.strftime("%Y-%m-%d %H:%M:%S"),
                           League="LoL Champions Korea", HasTime="1", Team1="Red", Team2="Blue", **values))


def add_fantasy(db):
    root = Path(__file__).parents[1]
    for path in ("scripts/create_fantasy.sql", "fonctions/fantasy/season_2027.sql",
                 "fonctions/fantasy/operations.sql"):
        db.exec_driver_sql((root / path).read_text(encoding="utf-8"))
    db.execute(text("""
        INSERT INTO fantasy.match_schedule
            (external_id,competition_code,team1_label,team2_label,scheduled_at_utc)
        VALUES ('lec','LEC','Alpha','Beta',now()+interval '1 day');
        INSERT INTO fantasy.schedule_coverage
            (competition_code,source,window_start,window_end,refreshed_at)
        VALUES ('LEC','Leaguepedia',now(),now()+interval '3 days',now())
    """))


def test_cross_year_and_external_schedule(monkeypatch):
    dec = datetime(2026, 12, 29, 17, tzinfo=timezone.utc)
    jan = dec + timedelta(days=7)
    before = dec - timedelta(hours=5)
    assert pro.calendar_window(before, dec, None) == week_bounds(dec)
    assert pro.calendar_window(before, dec, 1) == week_bounds(jan)
    assert pro.calendar_window(before, jan, None) == week_bounds(jan)
    fixtures = [other(dec), other(jan, Winner="2")]
    fixtures[1]["title"]["MatchId"] = "next"
    fixtures[1]["title"]["League"] = "LTA North"
    fetch, store = AsyncMock(return_value=fixtures), Mock(return_value=2)
    monkeypatch.setattr(pro, "cargo", fetch)
    monkeypatch.setattr(pro, "store_external", store)
    assert asyncio.run(pro.refresh_external()) == 2
    assert "LoL Champions Korea" in fetch.await_args.args[0]["where"]
    assert "EMEA" not in fetch.await_args.args[0]["where"]
    (first, last), = store.call_args.args
    assert (first["starts"], first["status"], last["starts"], last["winner"]) == (dec, "scheduled", jan, "Blue")
    assert pro.external_rows([other(dec, Winner="1", FF="2")])[0]["status"] == "cancelled"
    with pytest.raises(ValueError):
        pro.external_rows([other(dec), other(dec)])


def test_discord_commands_and_callback(monkeypatch):
    bot = ui.Client()
    cog.setup(bot)
    assert {c.resolved_name for c in bot.application_commands} >= {
        "competition_lol calendrier", "competition_lol pronostic", "competition_lol mes_votes",
        "competition_lol classement", "config_competition_lol maj",
    }
    now = datetime.now(timezone.utc)
    later = now + timedelta(hours=1)
    items = [SimpleNamespace(fixture=f"e{i}", starts=later, cutoff=later, refreshed_at=now,
                             league="LCK", team1="Red", team2="Blue", first_game=None, status="scheduled")
             for i in range(4)]
    monkeypatch.setattr(pro, "calendar", lambda *args: (items, 7, now))
    body, controls = cog.render("cal", 1, 2)
    assert "1/2" in body and len(controls) == 5
    cid = controls[0].to_dict()["components"][1]["custom_id"]
    ctx = SimpleNamespace(custom_id=cid, guild_id=7, author_id=4, send=AsyncMock(), defer=AsyncMock())
    asyncio.run(cog.LolPronostic.calendrier.callback(ctx))
    assert not ctx.send.await_args.kwargs["ephemeral"]
    asyncio.run(cog.LolPronostic.pronostic.callback(ctx))
    assert ctx.send.await_args.kwargs["ephemeral"]
    save = Mock(return_value=("Blue", later))
    monkeypatch.setattr(pro, "vote", save)
    asyncio.run(cog.LolPronostic.cast.callback(ctx))
    save.assert_called_once_with(7, 4, "e0", 2, pro.token(items[0]))
    assert "Blue" in ctx.send.await_args.args[0] and ctx.send.await_args.kwargs["ephemeral"]
    ctx.guild_id = None
    asyncio.run(cog.LolPronostic.cast.callback(ctx))
    assert save.call_count == 1


def test_vote_change_results_and_server_isolation(db):
    now = db.scalar(text("SELECT clock_timestamp()"))
    at = now + timedelta(days=1)
    pro.store_external(pro.external_rows([other(at)]))
    rows, total, _ = pro.calendar()
    match, = rows
    assert total == 1 and match.league == "LCK"

    def cast(guild, user, side):
        return pro.vote(guild, user, match.fixture, side, pro.token(match))

    cast(1, 1, 1)
    cast(1, 1, 2)
    cast(1, 1, 2)
    assert db.scalar(text("SELECT count(*) FROM pronostics.vote")) == 2
    cast(1, 2, 1)
    cast(1, 3, 2)
    cast(2, 1, 1)
    assert [r.pick for r in pro.history(1, 1)] == ["Blue"]
    assert [r.pick for r in pro.history(2, 1)] == ["Red"]
    assert not pro.leaderboard(1)
    pro.store_external(pro.external_rows([other(at, Winner="2")]))
    with pytest.raises(pro.VoteError, match="clos"):
        cast(1, 1, 1)
    assert [(r.position, r.user_id, r.points, r.games) for r in pro.leaderboard(1)] == [
        (1, 1, 1, 1), (1, 3, 1, 1), (3, 2, 0, 1),
    ]
    assert [(r.user_id, r.points) for r in pro.leaderboard(2)] == [(1, 0)]
    assert not pro.leaderboard(1, league="LEC")
    assert "+1 point" in cog.render("mine", 1, 1)[0]
    assert "<@1>" in cog.render("rank", 1, 1)[0]
    pro.store_external(pro.external_rows([other(at, Winner="1")]))
    assert pro.leaderboard(1)[0].user_id == 2
    pro.store_external(pro.external_rows([other(at, IsNullified="1")]))
    assert not pro.leaderboard(1)


def test_fantasy_fixture_validates_actual_start_and_all_games(db):
    add_fantasy(db)
    rows, _, _ = pro.calendar()
    m, = rows
    assert m.league == "LEC"
    for side in (1, 2):
        pro.vote(7, 1, m.fixture, side, pro.token(m))
    db.execute(text("""
        UPDATE pronostics.vote SET voted_at=now()-interval '10 minutes' WHERE pick='Alpha';
        UPDATE fantasy.match_schedule SET status='completed',games_expected=3;
        INSERT INTO fantasy.pro_team (id,name,external_id,competition_code)
        VALUES (1,'Alpha','Alpha','LEC'),(2,'Beta','Beta','LEC');
        INSERT INTO fantasy.game
            (external_game_id,schedule_id,competition_code,started_at,winner_team_id,source,game_number)
        VALUES ('first',1,'LEC',now()-interval '1 minute',1,'test',1),('second',1,'LEC',now(),2,'test',2)
    """))
    assert not pro.leaderboard(7)
    with pytest.raises(pro.VoteError, match="clos"):
        pro.vote(7, 1, m.fixture, 2, pro.token(m))
    db.execute(text("""
        INSERT INTO fantasy.game
            (external_game_id,schedule_id,competition_code,started_at,winner_team_id,source,game_number)
        VALUES ('last',1,'LEC',now(),1,'test',3)
    """))
    assert pro.history(7, 1)[0].pick == "Alpha"
    result, = pro.leaderboard(7)
    assert (result.points, result.games) == (1, 1)
    db.execute(text("UPDATE fantasy.match_schedule SET best_of=5"))
    assert not pro.leaderboard(7)  # 2–1 ne termine pas un BO5
    db.execute(text("UPDATE fantasy.match_schedule SET best_of=3"))
    assert pro.leaderboard(7)[0].points == 1


def test_stale_rescheduled_unconfirmed_and_changed_matches(db):
    add_fantasy(db)
    rows, _, _ = pro.calendar()
    m, = rows
    args = (1, 2, m.fixture, 1, pro.token(m))
    db.execute(text("UPDATE fantasy.match_schedule SET updated_at=now()-interval '3 hours'"))
    with pytest.raises(pro.VoteError, match="confirmer"):
        pro.vote(*args)
    db.execute(text("UPDATE fantasy.match_schedule SET updated_at=now()"))
    db.execute(text("UPDATE fantasy.schedule_coverage SET refreshed_at=now()-interval '3 hours'"))
    with pytest.raises(pro.VoteError, match="confirmer"):
        pro.vote(*args)
    db.execute(text("UPDATE fantasy.schedule_coverage SET refreshed_at=now(),source='LoL Esports'"))
    with pytest.raises(pro.VoteError, match="confirmer"):
        pro.vote(*args)
    db.execute(text("UPDATE fantasy.schedule_coverage SET source='Leaguepedia'"))
    db.execute(text("UPDATE fantasy.match_schedule SET team1_label='TBD'"))
    with pytest.raises(pro.VoteError, match="changé"):
        pro.vote(*args)
    rows, _, _ = pro.calendar()
    with pytest.raises(pro.VoteError, match="confirmer"):
        pro.vote(*args[:4], pro.token(rows[0]))
    db.execute(text("""
        UPDATE fantasy.match_schedule SET team1_label='Alpha', scheduled_at_utc=now()+interval '2 days'
    """))
    assert pro.vote(*args)[1] == m.cutoff
    db.execute(text("UPDATE pronostics.deadline SET cutoff=now()"))
    with pytest.raises(pro.VoteError, match="clos"):
        pro.vote(*args)


def test_mixed_calendar_pagination_and_league_filter(db):
    add_fantasy(db)
    at = db.scalar(text("SELECT scheduled_at_utc FROM fantasy.match_schedule"))
    items = [other(at) for _ in range(6)]
    for i, item in enumerate(items):
        item["title"]["MatchId"] = f"korea{i}"
    pro.store_external(pro.external_rows(items))
    first, total, _ = pro.calendar()
    second, _, _ = pro.calendar(page=2)
    assert total == 7 and len(first) == 4 and len(second) == 3
    assert len({m.fixture for m in first + second}) == 7
    assert pro.calendar(league="LCK")[1] == 6
    assert pro.calendar(league="LEC")[1] == 1
    assert pro.calendar(league="LFL")[1] == 0
    assert pro.calendar(weeks=4)[1] == 0
    # Une réimportation ne change ni l'identité ni les votes d'une série.
    m = first[0]
    pro.vote(7, 1, m.fixture, 1, pro.token(m))
    pro.store_external(pro.external_rows(items))
    after, _, _ = pro.calendar(page=2)
    assert [r.fixture for r in after] == [r.fixture for r in second]
    assert pro.history(7, 1)[0].pick == m.team1
