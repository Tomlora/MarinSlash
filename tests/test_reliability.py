"""Contrats de reprise LoL avec PostgreSQL, sans clé Riot ni accès Discord."""
import asyncio
import io
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import interactions
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from fonctions import lol_tracking as lol, reliability as reliable


@pytest.fixture
def db():
    url = os.getenv("RELIABILITY_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RELIABILITY_TEST_DATABASE_URL absent")
    assert make_url(url).database == "reliability_test"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("""
            DROP TABLE IF EXISTS tracker, channels_module, matchs, marin_sync, marin_lol_outbox;
            CREATE TABLE tracker(id_compte bigint PRIMARY KEY, server_id bigint, puuid text,
              id bigint, activation boolean, banned boolean, spec_send boolean,
              riot_id text, riot_tagline text);
            CREATE TABLE channels_module(server_id bigint, league_ranked boolean, activation boolean);
            CREATE TABLE matchs(joueur bigint, match_id text, mode text, victoire boolean,
              PRIMARY KEY(joueur,match_id));
            INSERT INTO tracker VALUES (1,10,'puuid',1,true,false,true,'old','TAG');
            INSERT INTO channels_module VALUES (10,true,true)
        """))
    lol.ensure_schema(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def row(db, table="tracker"):
    with db.connect() as conn:
        return conn.execute(text(f"SELECT * FROM {table}")).one_or_none()


def write(db, sql, **params):
    with db.begin() as conn:
        conn.execute(text(sql), params)


class Scenario:
    def __init__(self, engine, latest=2):
        self.engine = engine
        self.player = row(engine)
        self.history = [f"EUW1_{n}" for n in range(latest, 0, -1)]
        self.fetch = AsyncMock(side_effect=lambda start, size: self.history[start:start + size])
        self.account = AsyncMock(return_value=dict(puuid="puuid", gameName="New Name", tagLine="euw"))
        self.render = AsyncMock(side_effect=self.build)
        self.send = AsyncMock()
        self.fail_at = None

    async def build(self, game, me, name, tag, latest):
        assert (name, tag) == ("newname", "EUW")
        if game == self.fail_at:
            raise reliable.Incident("rate")
        await asyncio.to_thread(write, self.engine, """
            INSERT INTO matchs VALUES(1,:game,'RANKED',:win)
        """, game=game, win=int(game[5:]) % 2 == 0)
        if not latest:
            return {}, "RANKED", None, None
        return (interactions.Embed(title=game), "RANKED", interactions.File(io.BytesIO(b"PNG")),
                [interactions.Button(style=1, label="Records", custom_id="record")])

    def sync(self):
        return lol.sync(self.engine, self.player, self.fetch, self.account, self.render, self.send)


def test_pagination_checkpoint_and_single_recap_after_riot_failure(db):
    job = Scenario(db, 45)
    job.fail_at = "EUW1_22"
    with pytest.raises(reliable.Incident, match="rate"):
        asyncio.run(job.sync())
    assert [call.args[0] for call in job.fetch.await_args_list] == [0, 20, 40]
    assert row(db, "marin_lol_outbox").processed == 20
    state = row(db, "marin_sync")
    assert state.backlog == 24 and state.error == "rate" and state.retry_at > state.checked_at
    assert row(db).id == 1
    assert not job.send.called
    assert asyncio.run(job.sync()) is None
    write(db, "UPDATE marin_sync SET retry_at=now()")
    resumed = Scenario(db, 46)
    assert asyncio.run(resumed.sync()) == "45"
    assert not resumed.fetch.called
    assert [call.args[0] for call in resumed.render.await_args_list] == [f"EUW1_{n}" for n in range(22, 46)]
    resumed.send.assert_awaited_once()
    assert "44/44 en statistiques · 22 V / 22 D" in resumed.send.await_args.kwargs["content"]
    assert row(db, "marin_lol_outbox") is None
    assert row(db, "marin_sync").attempts == 0
    assert (row(db).id, row(db).riot_id, row(db).spec_send) == (45, "newname", False)


def test_discord_replay_keeps_payload_before_riot_and_uses_same_nonce(db):
    job = Scenario(db)
    job.send.side_effect = reliable.Incident("permission")
    with pytest.raises(reliable.Incident, match="permission"):
        asyncio.run(job.sync())
    state = row(db, "marin_sync")
    assert state.pending_since and state.failing_since and state.error == "permission"
    assert row(db).id == 1
    write(db, "UPDATE marin_sync SET retry_at=now()")
    db.dispose()
    resumed = Scenario(db)
    assert asyncio.run(resumed.sync()) == "2"
    assert not resumed.fetch.called and not resumed.account.called and not resumed.render.called
    args = resumed.send.await_args.kwargs
    assert args["nonce"] == job.send.await_args.kwargs["nonce"] and args["enforce_nonce"]
    assert args["embeds"] == [{"title": "EUW1_2"}]
    assert args["components"][0]["components"][0]["label"] == "Records"
    assert args["files"].open_file().read() == b"PNG"
    assert row(db).id == 2 and row(db, "marin_sync").pending_since is None
    assert asyncio.run(Scenario(db).sync()) is None


def test_missing_acknowledgment_keeps_lol_cursor(db):
    job = Scenario(db)
    job.send.return_value = None
    with pytest.raises(reliable.Incident, match="discord"):
        asyncio.run(job.sync())
    assert row(db).id == 1
    assert row(db, "marin_lol_outbox").payload
    assert row(db, "marin_sync").pending_since


def test_long_rate_pause_persists_without_advancing_cursor(db):
    job = Scenario(db)
    job.fetch.side_effect = reliable.Incident("rate", status=429, retry_after=400)
    with pytest.raises(reliable.Incident, match="rate"):
        asyncio.run(job.sync())
    state = row(db, "marin_sync")
    assert state.error == "rate" and (state.retry_at - state.checked_at).total_seconds() == 400
    assert row(db).id == 1 and not job.render.called and not job.send.called


def test_previously_saved_game_gets_summary_without_duplicate_sql(db):
    write(db, "INSERT INTO matchs VALUES(1,'EUW1_2','FLEX',true)")
    job = Scenario(db)
    assert asyncio.run(job.sync()) == "2"
    job.render.assert_not_awaited()
    assert job.send.await_args.args == ("FLEX",)
    assert "1 V / 0 D" in job.send.await_args.kwargs["content"]


def test_overlap_lease_and_stale_account_cannot_send(db):
    job = Scenario(db)

    async def scenario():
        async with reliable.tracking(db, 10, "lol", 1) as first:
            assert first
            assert await job.sync() is None
            job.fetch.assert_not_awaited()
        job.render.side_effect = None
        job.render.return_value = ({}, "Remake", None, None)
        assert await job.sync() == "2"
        with pytest.raises(reliable.Incident):
            await job.sync()
        job.send.assert_not_awaited()
    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["banned=true", "activation=false", "puuid='other'"])
def test_account_changes_during_retry_do_not_leak_recap(db, reason):
    job = Scenario(db)
    job.send.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        asyncio.run(job.sync())
    assert row(db, "marin_sync").error == "discord"
    write(db, f"UPDATE tracker SET {reason}; UPDATE marin_sync SET retry_at=now()")
    job.send.reset_mock()
    if reason == "banned=true":
        assert asyncio.run(job.sync()) == "2"
    else:
        with pytest.raises(reliable.Incident):
            asyncio.run(job.sync())
    job.send.assert_not_awaited()


def test_pagination_rejects_bad_data_and_infinite_pages():
    async def run():
        for invalid in [None, {"status": 403}, ["", "2"], ["a", "b"]]:
            with pytest.raises(reliable.Incident, match="riot"):
                await reliable.missed_matches(AsyncMock(return_value=invalid), "0", 2)
        fetch = AsyncMock(side_effect=[["5", "4", "3"], ["3", "2", "1"]])
        assert await reliable.missed_matches(fetch, "1", 3) == ["2", "3", "4", "5"]
    asyncio.run(run())


def test_riot_trace_throttles_and_pauses_only_riot_requests(monkeypatch):
    async def scenario():
        key = "test-lol"
        monkeypatch.setattr(reliable, "_paused", {})
        monkeypatch.setattr(reliable, "_next", {})
        monkeypatch.setattr(reliable, "_interval", {})
        trace = reliable.riot_trace(key)
        trace.freeze()
        response = SimpleNamespace(status=429, headers={"Retry-After": "9", "X-App-Rate-Limit": "20:1,100:120"},
                                   release=lambda: None)
        request = SimpleNamespace(url=SimpleNamespace(host="europe.api.riotgames.com"), response=response)
        start = reliable.time.monotonic()
        await trace.on_request_start.send(None, None, request)
        with pytest.raises(reliable.Incident, match="rate"):
            await trace.on_request_end.send(None, None, request)
        assert reliable._paused[key] >= start + 9
        assert reliable._interval[key] == 1.2
        request.url.host = "ddragon.leagueoflegends.com"
        await trace.on_request_end.send(None, None, request)
    asyncio.run(scenario())


@pytest.mark.parametrize("status, code", [(401, "key"), (403, "key"), (404, "riot"), (503, "riot")])
def test_riot_trace_distinguishes_http_errors_and_preserves_spectator_404(status, code):
    async def scenario():
        trace = reliable.riot_trace("test-http")
        trace.freeze()
        request = SimpleNamespace(
            url=SimpleNamespace(host="euw1.api.riotgames.com", path="/riot/account/v1/accounts/by-puuid/secret"),
            response=SimpleNamespace(status=status, headers={}, release=lambda: None),
        )
        with pytest.raises(reliable.Incident) as info:
            await trace.on_request_end.send(None, None, request)
        assert reliable.error_code(info.value) == code
        message = reliable.describe_error(info.value)
        assert f"HTTP {status}" in message and "compte" in message and "secret" not in message
        request.url.path = "/lol/spectator/v5/active-games/by-summoner/secret"
        request.response.status = 404
        await trace.on_request_end.send(None, None, request)
    asyncio.run(scenario())


@pytest.mark.parametrize("code", ["unavailable", "unconfirmed"])
def test_fantasy_notice_failure_preserves_delivery_code(code):
    # La file des notifications enregistre str(exc) pour les envois à reprendre.
    error = reliable.Incident(code)
    assert str(error) == reliable.error_code(error, pending=True) == code
    assert reliable.describe_error(error).startswith(f"{code} · ")


def test_logs_do_not_include_unsanitized_text_or_confuse_discord_and_riot():
    import aiohttp
    limited = reliable.Incident("rate", status=429, rate_type="secret")
    assert "secret" not in reliable.describe_error(limited)
    assert "secret" not in reliable.describe_error(ValueError("secret"))
    assert "secret" not in reliable.describe_error(reliable.Incident("secret"))
    with pytest.raises(reliable.Incident) as info:
        with reliable.discord_request():
            raise aiohttp.ClientResponseError(None, (), status=429, message="secret")
    message = reliable.describe_error(info.value)
    assert "discord" in message and "HTTP 429" in message and "Riot" not in message and "secret" not in message


def test_riot_retry_never_replays_processing_or_non_429_failures():
    async def scenario():
        session = MagicMock()
        with pytest.raises(reliable.Incident, match="rate"):
            async with reliable.riot_get(session, "test"):
                raise reliable.Incident("rate", status=429)
        session.get.assert_called_once()
        session.get.reset_mock()
        session.get.return_value.__aenter__.side_effect = reliable.Incident("key", status=403)
        with pytest.raises(reliable.Incident, match="key"):
            async with reliable.riot_get(session, "test"):
                pytest.fail("Aucune lecture après un refus")
        session.get.assert_called_once()
    asyncio.run(scenario())
