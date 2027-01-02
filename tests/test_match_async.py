"""Exercise the real worker and cog methods without a Discord/Riot connection."""
import ast
import asyncio
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
import importlib.util
import io
import logging
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
from urllib.parse import quote

import aiohttp
import interactions
import pandas as pd
from PIL import Image
from fonctions.lol_modes import ARAM_MAYHEM, ARAM_MODES, ARAM_QUEUES, RECORD_MINUTES
from fonctions.lol_season import season_activity
from fonctions import reliability
from test_discord_commands import load
import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("match_worker_test", ROOT / "fonctions/match_worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def method(name, **dependencies):
    """Load an actual handler while avoiding bot startup and production secrets."""
    tree = ast.parse((ROOT / "cogs/leagueoflegends.py").read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LeagueofLegends")
    node = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    node.decorator_list = []
    namespace = dict(asyncio=asyncio, io=io, interactions=interactions, logging=logging, reliability=reliability,
                     run_match_job=worker.run_match_job, Path=Path, pd=pd,
                     SlashContext=object, chan_discord=object, aiohttp=aiohttp,
                     ARAM_MAYHEM=ARAM_MAYHEM, ARAM_MODES=ARAM_MODES, ARAM_QUEUES=ARAM_QUEUES,
                     RECORD_MINUTES=RECORD_MINUTES)
    namespace.update(dependencies)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(ROOT / "cogs/leagueoflegends.py"), "exec"), namespace)
    return namespace[name]


async def wait_until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.005)


def test_blocking_job_keeps_heartbeat_responsive_and_owns_its_http_session():
    async def scenario():
        loop = asyncio.get_running_loop()
        main_thread = threading.get_ident()
        entered, release = threading.Event(), threading.Event()
        paths, sessions = [], []

        async def build(*, image_path):
            assert threading.get_ident() != main_thread
            assert asyncio.get_running_loop() is not loop
            async with aiohttp.ClientSession() as session:
                sessions.append(session)
                entered.set()
                # Models a slow synchronous SQL/Pillow call; only the bot can release it.
                assert release.wait(3), "Discord loop was blocked by generation"
                path = Path(image_path + ".png")
                paths.append(path)
                Image.new("RGB", (16, 16), "blue").save(path)
                return path.read_bytes()

        task = asyncio.create_task(worker.run_match_job(build))
        try:
            await wait_until(entered.is_set)
            for _ in range(10):
                await asyncio.sleep(0.005)  # Simulated Discord heartbeat.
                assert not task.done()
        finally:
            release.set()
        png = await task
        assert Image.open(io.BytesIO(png)).size == (16, 16)
        assert sessions[0].closed
        assert not paths[0].parent.exists()

    asyncio.run(scenario())


def test_cancelled_worker_does_not_overlap_next_job_or_leave_temp_files():
    async def scenario():
        entered, release = threading.Event(), threading.Event()
        order, paths = [], []

        async def build(label, *, image_path):
            paths.append(Path(image_path))
            order.append(label + " start")
            if label == "one":
                entered.set()
                assert release.wait(3)
            order.append(label + " end")
            return label

        first = asyncio.create_task(worker.run_match_job(build, "one"))
        await wait_until(entered.is_set)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(worker.run_match_job(build, "two"))
        try:
            await asyncio.sleep(0.03)
            assert order == ["one start"]
        finally:
            release.set()
        assert await second == "two"
        assert order == ["one start", "one end", "two start", "two end"]
        assert paths[0] != paths[1]
        assert all(not path.parent.exists() for path in paths)

    asyncio.run(scenario())


def test_failed_job_cleans_files_propagates_error_and_releases_queue():
    async def scenario():
        directories = []

        async def fail(*, image_path):
            path = Path(image_path + ".png")
            path.write_bytes(b"partial PNG")
            directories.append(path.parent)
            raise ValueError("database unavailable")

        with pytest.raises(ValueError, match="database unavailable"):
            await worker.run_match_job(fail)
        assert not directories[0].exists()

        async def good(*, image_path):
            return 42

        assert await worker.run_match_job(good) == 42

    asyncio.run(scenario())


@pytest.mark.parametrize("capture", [False, True])
def test_actual_printinfo_preserves_buttons_and_challenge_loop(capture):
    async def scenario():
        main_thread = threading.get_ident()
        main_loop = asyncio.get_running_loop()
        original = [interactions.ActionRow(*[
            interactions.Button(style=1, label=label, custom_id=label)
            for label in ["Records", "Teamfight", "Ganks", "Détail du score", "Différentiel d'or"]
        ])]

        async def build(*args, image_path, **kwargs):
            assert threading.get_ident() != main_thread
            assert kwargs["check_records"] is False
            return interactions.Embed(title="Match"), "RANKED", b"PNG", original, "EUW1_1", "puuid"

        async def snapshot(joueur, puuid, match_id, **kwargs):
            assert asyncio.get_running_loop() is main_loop
            assert (joueur, puuid, match_id, kwargs["capture"]) == (1, "puuid", "EUW1_1", capture)
            return {}

        # Load the actual component composer (no DB imports).
        ui_spec = importlib.util.spec_from_file_location("challenge_ui_test", ROOT / "fonctions/challenge_ui.py")
        ui = importlib.util.module_from_spec(ui_spec)
        ui_spec.loader.exec_module(ui)
        handler = method("printInfo", recap_snapshot=snapshot, recap_components=ui.recap_components)
        owner = SimpleNamespace(_build_recap=build, _recap_counts=Counter(), _recap_tasks=set(), compte_loading=set())
        result = await handler(owner, 1, "Player", "EUW", 0, True, capture_challenges=capture, check_records=False)
        embed, mode, file, components = result
        assert mode == "RANKED" and file.open_file().read() == b"PNG"
        assert file.file_name == "resume.png"
        assert [b.label for row in components for b in row.components] == [
            "Records", "Teamfight", "Ganks", "Détail du score", "Différentiel d'or", "Challenges",
        ]
        assert not owner.compte_loading and not owner._recap_counts

    asyncio.run(scenario())


def test_actual_printinfo_cancellation_keeps_account_busy_until_cleanup():
    async def scenario():
        entered, release = threading.Event(), threading.Event()

        async def build(*args, image_path, **kwargs):
            entered.set()
            assert release.wait(3)
            return {}, "Doublon", None, None, None, None

        owner = SimpleNamespace(_build_recap=build, _recap_counts=Counter(), _recap_tasks=set(), compte_loading=set())
        handler = method("printInfo")
        task = asyncio.create_task(handler(owner, 1, "Player", "EUW", 0, True))
        await wait_until(entered.is_set)
        try:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert "player" in owner.compte_loading
            assert len(owner._recap_tasks) == 1
        finally:
            release.set()
        await wait_until(lambda: not owner._recap_tasks)
        assert not owner.compte_loading

    asyncio.run(scenario())


@pytest.mark.parametrize("fail", [False, True])
def test_actual_pipeline_closes_session_on_duplicate_or_error(fail):
    sessions = []

    class FakeMatch:
        def __init__(self, **kwargs):
            self.session = None
            self.thisQId = 420
            self.thisQ = "RANKED"
            self.season = 16
            self.last_match = "EUW1_1"
            self.id_compte = 1

        async def get_data_riot(self):
            self.session = aiohttp.ClientSession()
            sessions.append(self.session)
            if fail:
                raise RuntimeError("Riot unavailable")

        async def run(self, **kwargs):
            pass

    def read(sql, **kwargs):
        if sql.startswith('SELECT tracker.discord'):
            return {0: {"discord": 1}}
        return pd.DataFrame({"season": [16], "discord": [1]}).T

    handler = method("_build_recap", MatchLol=FakeMatch, timer=lambda fn: fn,
                     get_stat_null_rules=lambda: {}, lire_bdd_perso=read)

    async def scenario():
        if fail:
            with pytest.raises(RuntimeError, match="Riot unavailable"):
                await worker.run_match_job(handler, None, 1, "Player", "EUW", 0, True)
        else:
            result = await worker.run_match_job(handler, None, 1, "Player", "EUW", 0, True)
            assert result[1] == "Doublon"
        assert sessions[0].closed

    asyncio.run(scenario())


@pytest.mark.parametrize("duration", [5, 25])
def test_historical_recap_keeps_pending_predictions_for_latest_game(duration):
    writes = []

    class Match:
        def __init__(self, **kwargs):
            self.thisTime = duration
            self.thisQId, self.thisQ = 450, "ARAM"
            self.last_match = "EUW1_12"

        async def get_data_riot(self):
            pass

        async def run(self, **kwargs):
            pass

        async def save_data(self):
            assert self.historical and self.thisRank == "Inconnu"
            writes.append("match")

        async def save_scoring_data(self):
            writes.append("score")

    handler = method("_build_recap", MatchLol=Match, timer=lambda fn: fn,
                     lire_bdd_perso=lambda *args, **kwargs: pd.DataFrame(),
                     requete_perso_bdd=lambda *args: pytest.fail("Suppression des prédictions en attente"))
    result = asyncio.run(handler(None, 1, "player", "EUW", 0, True, image_path="", historical=True))
    assert result[:2] == ({}, "ARAM")
    assert writes == (["match", "score"] if duration == 25 else [])

    source = ROOT / "fonctions/match/save_data.py"
    cls = next(node for node in ast.parse(source.read_text(encoding="utf-8")).body
               if isinstance(node, ast.ClassDef) and node.name == "SaveDataMixin")
    insert = next(node for node in cls.body if getattr(node, "name", "") == "_insert_match_data")
    params = []
    scope = {"requete_perso_bdd": lambda sql, values: params.append(values["link_predictions"])}
    exec(compile(ast.Module(body=[insert], type_ignores=[]), str(source), "exec"), scope)
    for historical in (True, False):
        scope["_insert_match_data"](SimpleNamespace(_get_match_params=dict, historical=historical))
    assert params == [False, True]


def test_actual_game_does_sql_off_loop_and_sends_on_discord_loop():
    async def scenario():
        main_thread = threading.get_ident()
        calls, sent = [], []

        def db(label, result):
            def call(*args, **kwargs):
                assert threading.get_ident() != main_thread, label
                calls.append(label)
                return result
            return call

        def read(sql, **kwargs):
            assert threading.get_ident() != main_thread
            return pd.DataFrame({0: {"save_records": True}}) if "save_records" in sql else pd.DataFrame()

        async def defer(**kwargs):
            assert threading.get_ident() == main_thread

        async def send(**kwargs):
            assert threading.get_ident() == main_thread
            sent.append(kwargs)

        components = [interactions.Button(style=1, label="Challenges", custom_id="test")]

        async def print_info(*args, **kwargs):
            assert kwargs["check_records"] is True
            return interactions.Embed(title="Match"), "RANKED", "file", components

        ctx = SimpleNamespace(guild_id=1, author=SimpleNamespace(id=2), defer=defer, send=send)
        handler = method("game", get_tag=db("tag", "EUW"),
                         chan_discord=db("channels", SimpleNamespace()),
                         get_id_account_bdd=db("account", 1), lire_bdd_perso=read)
        await handler(SimpleNamespace(printInfo=print_info), ctx, "Player", ce_channel=True)
        assert calls == ["tag", "channels", "account"]
        assert sent[0]["components"] is components

    asyncio.run(scenario())


@pytest.mark.parametrize("mode,channel", [("RANKED", 10), ("ARENA 2v2", 20), ("ARAM", 30), ("ARAM MAYHEM", 30)])
def test_actual_live_recap_keeps_routing_and_challenge_capture(mode, channel):
    async def scenario():
        thread = threading.get_ident()
        events = []
        player = SimpleNamespace(server_id=1, id_compte=2, puuid="puuid", challenges=True, insights=True,
                                 banned=False, save_records=False, spec_tracker=False, riot_id="player",
                                 riot_tagline="EUW", discord=3)

        async def prepare(*args, **kwargs):
            assert kwargs["capture_challenges"] == (not kwargs["historical"])
            assert kwargs["check_records"] is False
            events.append(kwargs["identifiant_game"])

        async def send(**kwargs):
            assert threading.get_ident() == thread
            assert kwargs["components"] == ["buttons"]
            events.append("sent")

        async def fetch_channel(value):
            assert value == channel
            return SimpleNamespace(send=send, guild=SimpleNamespace(id=1))

        def channels(*args):
            assert threading.get_ident() != thread
            return SimpleNamespace(server_id=1, tracklol=10, tft=20, lol_others=30)

        async def page(session, puuid, params, strict):
            assert strict and puuid == "puuid" and params["start"] == 20
            return ["EUW1_1"]

        async def sync(engine, row, fetch_page, account, render, publish):
            assert row == player
            assert await fetch_page(20, 20) == ["EUW1_1"]
            await render("EUW1_1", {}, "player", "EUW", False)
            await render("EUW1_2", {}, "player", "EUW", True)
            await publish(mode, components=["buttons"])
            return "2"

        async def rank(*args):
            events.append("rank")

        owner = SimpleNamespace(printInfo=prepare, bot=SimpleNamespace(fetch_channel=fetch_channel), updaterank=rank)
        handler = method("_sync_account", season_activity=season_activity, chan_discord=channels,
                         get_list_matchs_with_puuid=page, api_key_lol="test", engine=None,
                         lol_tracking=SimpleNamespace(sync=sync))
        await handler(owner, player, None)
        expected = ["EUW1_1", "EUW1_2", "sent"]
        if mode != "ARAM MAYHEM":
            expected.append("rank")
        assert events == expected

    asyncio.run(scenario())


@pytest.fixture
def lol_queues(load):
    import sys

    # La table de production peut ne pas encore contenir la file Mayhem.
    sys.modules["fonctions.gestion_bdd"].lire_bdd_perso.side_effect = [
        pd.DataFrame({"IRON": {"id": 1}}),
        pd.DataFrame({420: {"mode": "RANKED"}, 450: {"mode": "ARAM"}}),
    ]
    return load("utils.lol")


@pytest.mark.parametrize("queue,mode", [(450, "ARAM"), (2400, "ARAM MAYHEM"), (9999, "OTHER")])
def test_match_keeps_riot_queue_id_and_separates_aram_modes(load, lol_queues, queue, mode):
    load("fonctions.match.utils")
    base = load("fonctions.match.matchlol_base")
    base.get_summonerinfo_by_puuid = AsyncMock(return_value={"profileIconId": 7, "summonerLevel": 42})
    base.get_version = AsyncMock()
    base.get_champ_list = AsyncMock()
    players = [str(i) for i in range(10)]
    base.get_match_detail = AsyncMock(return_value={
        "metadata": {"participants": players},
        "info": {"queueId": queue, "participants": [{"summonerId": p} for p in players]},
    })
    match = SimpleNamespace(index=None, count=None, queue=0, me={"puuid": players[0]},
                            identifiant_game="EUW1_12", params_me={})

    async def scenario():
        try:
            await base.MatchLolBase.get_data_riot(match)
            assert (match.thisQId, match.thisQ) == (queue, mode)
        finally:
            await match.session.close()

    asyncio.run(scenario())


@pytest.fixture
def spectator(load, lol_queues):
    riot = load("fonctions.match.riot_api")
    riot.get_version = AsyncMock(return_value={"n": {"profileicon": "16.1"}})
    riot.get_champ_list = AsyncMock(return_value={"data": {"Lux": {"key": "99", "id": "Lux"}}})
    masteries = load("fonctions.match.masteries")
    session = MagicMock()
    game = {"gameId": 123, "gameQueueConfigId": 420, "participants": [
        {"puuid": "other", "teamId": 200, "riotId": "Player#NA", "championId": 12},
        {"puuid": "target", "teamId": 100, "riotId": "My Player#EUW", "championId": 99, "profileIconId": 7},
    ]}
    response = Mock(status=200, json=AsyncMock(return_value=game))
    session.get.return_value.__aenter__.return_value = response
    member = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=1)))
    owner = SimpleNamespace(bot=SimpleNamespace(fetch_member=AsyncMock(return_value=member)))
    player = SimpleNamespace(id_compte=9, server_id=7, puuid="target", discord=42, id="122",
                             riot_id="player", riot_tagline="EUW", spec_tracker=True, spec_send=False, banned=False)
    write = Mock()
    handler = method("_spectator", get_spectator_data=masteries.get_spectator_data,
                     quote=quote, reliability=reliability, requete_perso_bdd=write)
    owner._spectator = lambda *args: handler(owner, *args)
    sync = method("_sync_account", engine=None, lol_tracking=SimpleNamespace(sync=AsyncMock(return_value=None)))
    return SimpleNamespace(run=lambda: asyncio.run(sync(owner, player, session)), player=player, game=game,
                           response=response, send=member.send, write=write, riot=riot, bot=owner.bot)


def test_spectator_no_game_is_normal(spectator, caplog):
    spectator.response.status = 404
    spectator.run()
    spectator.response.json.assert_not_awaited()
    spectator.riot.get_version.assert_not_awaited()
    spectator.bot.fetch_member.assert_not_awaited()
    spectator.write.assert_not_called()
    assert not caplog.records


@pytest.mark.parametrize("queue,mode", [(420, "RANKED"), (450, "ARAM"), (2400, "ARAM MAYHEM")])
def test_spectator_active_game_uses_puuid_and_confirms_dm(spectator, caplog, queue, mode):
    spectator.game["gameQueueConfigId"] = queue
    spectator.run()
    spectator.bot.fetch_member.assert_awaited_once_with(42, 7)
    spectator.send.assert_awaited_once()
    kwargs = spectator.send.await_args.kwargs
    embed = kwargs["embeds"]
    assert "My%20Player%23EUW,Player%23NA" in embed.fields[1].value
    assert "lux/build/" in embed.fields[-1].value and embed.thumbnail.url.endswith("/7.png")
    assert embed.fields[0].value == mode and kwargs["enforce_nonce"]
    assert spectator.write.call_args.args[1] == {"id_compte": 9, "puuid": "target"}
    assert not caplog.records


def test_spectator_ignores_finished_game(spectator, caplog):
    spectator.player.id = "EUW1_123"
    spectator.run()
    spectator.bot.fetch_member.assert_not_awaited()
    spectator.write.assert_not_called()
    assert not caplog.records


def test_spectator_keeps_links_when_assets_are_missing(spectator):
    spectator.riot.get_version.side_effect = TimeoutError
    for participant in spectator.game["participants"]:
        participant.pop("riotId")
    spectator.run()
    embed = spectator.send.await_args.kwargs["embeds"]
    assert "op.gg" in embed.fields[1].value and len(embed.fields) == 3
    spectator.write.assert_called_once()


@pytest.mark.parametrize("error", ["no_ack", "discord", "riot"])
def test_spectator_failure_does_not_invalidate_match_tracking(spectator, caplog, error):
    if error == "riot":
        spectator.response.status = 503
        spectator.response.raise_for_status.side_effect = aiohttp.ClientError("secret")
    elif error == "discord":
        spectator.send.side_effect = TimeoutError("secret")
    else:
        spectator.send.return_value = None
    spectator.run()
    spectator.write.assert_not_called()
    assert "Alerte spectateur LoL" in caplog.text and "secret" not in caplog.text
    if error == "riot":
        spectator.send.assert_not_awaited()
    else:
        assert "envoi Discord en échec" in caplog.text


@pytest.mark.parametrize("final_status", [200, 429])
def test_history_retries_one_get_after_shared_cooldown(load, monkeypatch, caplog, final_status):
    riot = load("fonctions.match.riot_api")
    riot.region = "europe"
    riot.api_key_lol = "secret-token"
    trace = reliability.riot_trace("lol")
    trace.freeze()
    clock = SimpleNamespace(now=10)
    calls = []

    async def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(reliability, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(reliability, "asyncio", SimpleNamespace(sleep=sleep))
    for name in ("_next", "_paused", "_interval"):
        monkeypatch.setattr(reliability, name, {})

    @asynccontextmanager
    async def get(url, params):
        from yarl import URL
        request = SimpleNamespace(url=URL(url).with_query(params))
        await trace.on_request_start.send(None, None, request)
        calls.append(clock.now)
        response = request.response = Mock(
            status=429 if len(calls) == 1 else final_status,
            headers={"Retry-After": "9", "X-Rate-Limit-Type": "method", "X-Method-Rate-Limit": "2:4"},
            json=AsyncMock(return_value=["EUW1_12"]),
        )
        await trace.on_request_end.send(None, None, request)
        yield response

    history = riot.get_list_matchs_with_puuid(SimpleNamespace(get=get), "secret-puuid", strict=True)
    if final_status == 200:
        assert asyncio.run(history) == ["EUW1_12"]
    else:
        with pytest.raises(reliability.Incident, match="rate"):
            asyncio.run(history)
        assert reliability._paused["lol"] == 28
    assert calls == [10, 19]
    assert reliability._interval[("lol", "europe.api.riotgames.com", "historique")] == 2
    assert "HTTP 429" in caplog.text and "historique" in caplog.text
    assert "quota=method" in caplog.text and "pause=9 s" in caplog.text
    assert "secret" not in caplog.text and "api_key" not in caplog.text


def test_rank_failure_after_delivery_keeps_spectator_and_does_not_report_an_interruption(caplog):
    owner = SimpleNamespace(
        updaterank=AsyncMock(side_effect=reliability.Incident("rate", status=429)),
        _spectator=AsyncMock(),
    )
    player = SimpleNamespace(id_compte=1, server_id=3, banned=False, riot_id="secret", riot_tagline="secret",
                             spec_tracker=True, puuid="secret", discord=42)
    handler = method("_sync_account", engine=None, lol_tracking=SimpleNamespace(sync=AsyncMock(return_value="42")),
                     chan_discord=Mock(), season_activity=season_activity)
    asyncio.run(handler(owner, player, None))
    owner.updaterank.assert_awaited_once()
    owner._spectator.assert_awaited_once_with(player, None, "42")
    assert "Mise à jour du rang" in caplog.text and "HTTP 429" in caplog.text
    assert "interrompu" not in caplog.text and "secret" not in caplog.text


@pytest.fixture
def game_multi():
    history = AsyncMock()
    player = pd.DataFrame({"player": {"puuid": "secret", "id_compte": 1}})
    saved = pd.DataFrame({0: {"match_id": "EUW1_12"}})
    handler = method("game_multi",
                     get_list_matchs_with_puuid=history, chan_discord=Mock(), sleep=AsyncMock(),
                     get_id_account_bdd=Mock(return_value=1),
                     lire_bdd_perso=Mock(side_effect=[pd.DataFrame(), player, pd.DataFrame(), saved]))
    ctx = SimpleNamespace(guild_id=1, author=SimpleNamespace(id=1), defer=AsyncMock(), send=AsyncMock())
    owner = SimpleNamespace(compte_loading=set(), bot=SimpleNamespace(fetch_channel=AsyncMock()),
                            printInfo=AsyncMock(return_value=({}, "ARAM MAYHEM", None, None)))
    return SimpleNamespace(run=lambda: asyncio.run(handler(owner, ctx, "player", "euw")),
                           history=history, ctx=ctx, recap=owner.printInfo)


def test_game_multi_recovers_mayhem_and_skips_saved_aram(game_multi):
    game_multi.history.side_effect = [[], [], ["EUW1_12"], ["EUW1_13"]]
    game_multi.run()
    assert [call.kwargs["queue"] for call in game_multi.history.await_args_list] == [420, 440, 450, 2400]
    game_multi.recap.assert_awaited_once()
    assert game_multi.recap.await_args.kwargs["identifiant_game"] == "EUW1_13"


def test_game_multi_shares_limiter_and_closes_session_on_failure(game_multi, caplog):
    history, ctx = game_multi.history, game_multi.ctx
    history.side_effect = [["EUW1_12"], reliability.Incident("rate", status=429)]
    game_multi.run()
    session = history.await_args.args[0]
    assert session.closed and session.trace_configs
    assert history.await_count == 2 and history.await_args.kwargs["strict"]
    assert "indisponible" in ctx.send.await_args.args[0]
    assert "HTTP 429" in caplog.text and "secret" not in caplog.text


def test_actual_tracker_tick_moves_sql_off_loop_and_isolates_failures(caplog):

    async def scenario():
        thread = threading.get_ident()
        attempts = []

        def rows(*args):
            assert threading.get_ident() != thread
            return [SimpleNamespace(id_compte=i) for i in (1, 2)]

        async def sync(row, session):
            attempts.append((row.id_compte, session))
            if row.id_compte == 1:
                raise reliability.Incident("rate", status=429, rate_type="application", retry_after=12)

        owner = SimpleNamespace(_update_lock=asyncio.Lock(), _sync_account=sync)
        tracking = SimpleNamespace(ensure_schema=lambda engine: None)
        await method("update", fetch_rows=rows, reliability=reliability, engine=None, lol_tracking=tracking)(owner)
        assert [i for i, _ in attempts] == [1, 2]
        assert all(session.closed for _, session in attempts)
        assert "Suivi LoL interrompu pour le compte 1 (rate · quota Riot atteint" in caplog.text
        assert "HTTP 429" in caplog.text and "quota=application" in caplog.text and "pause=12 s" in caplog.text

    asyncio.run(scenario())


@pytest.fixture
def match_run():
    tree = ast.parse((ROOT / "fonctions/match/matchlol.py").read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MatchLol")
    node = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "run")
    node.decorator_list = []
    namespace = {"aiohttp": aiohttp, "ARAM_MAYHEM": ARAM_MAYHEM}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "matchlol.py", "exec"), namespace)
    return namespace["run"]


@pytest.mark.parametrize("mode", ["ARAM", "ARAM MAYHEM"])
def test_match_run_reuses_session_created_for_riot(mode, match_run):

    async def scenario():
        async def step(*args, **kwargs):
            pass

        async with aiohttp.ClientSession() as session:
            owner = SimpleNamespace(session=session, thisQ=mode, thisId=0, nb_joueur=10,
                                    moba_ok=mode == "ARAM MAYHEM", _load_rank_data_riot=AsyncMock())
            for name in ("prepare_data", "_extract_team_data", "_extract_comparison_data",
                         "_extract_masteries", "_load_items_data",
                         "calculate_all_scores", "save_player_scoring_data", "detection_gap",
                         "calcul_badges", "traitement_objectif"):
                setattr(owner, name, step)
            await match_run(owner)
            assert owner.session is session
            if mode == "ARAM MAYHEM":
                owner._load_rank_data_riot.assert_not_awaited()
                assert owner.liste_tier == owner.liste_rank == owner.liste_lp == [None] * 10
            else:
                owner._load_rank_data_riot.assert_awaited_once()

    asyncio.run(scenario())


def test_mayhem_recap_saves_unranked_match_and_checks_only_mayhem_records(
    load, lol_queues, match_run, monkeypatch, tmp_path,
):
    """Du détail Riot au PNG, sans base, fournisseur de rang, ni bot connecté."""
    import sys

    for module in ("masteries", "recap_details"):
        monkeypatch.setitem(sys.modules, f"fonctions.match.{module}", MagicMock())
    for module in ("utils", "scoring_inputs", "pro_team_logos", "image_modern_common"):
        load(f"fonctions.match.{module}")
    base = load("fonctions.match.matchlol_base")
    team = load("fonctions.match.matchlol_team")
    image = load("fonctions.match.image")
    save = load("fonctions.match.save_data")
    image.get_image = AsyncMock(return_value=Image.new("RGBA", (16, 16)))
    image.getRanks = AsyncMock()
    image.lire_bdd_perso = Mock(return_value=pd.DataFrame())
    writes = image.requete_perso_bdd = Mock()
    params = []

    class Match(base.MatchLolBase, team.MatchLolTeamData, image.ImageGenerationMixin, save.SaveDataMixin):
        run = match_run
        _extract_masteries = _load_items_data = calculate_all_scores = AsyncMock()
        save_player_scoring_data = detection_gap = calcul_badges = traitement_objectif = AsyncMock()
        sauvegarde_embed = Mock()
        calcul_scoring = staticmethod(lambda i: i)

        def __init__(self, **kwargs):
            self._init_default_attributes()
            self.id_compte, self.riot_id, self.riot_tag = 1, "player0", "EUW"
            self.last_match, self.puuid, self.season, self.split = "EUW1_12", "p0", 17, 1
            self.version = {"n": {"profileicon": "1", "champion": "1", "item": "1"}}
            self.current_champ_list = {"data": {"Lux": {"key": "99", "id": "Lux"}}}
            self.mastery_level, self.player_rank = [1] * 10, 1

        async def get_data_riot(self):
            self.thisQId, self.thisQ = 2400, lol_queues.dict_id_q[2400]
            players = [defaultdict(int, summonerName=f"player{i}", riotIdGameName=f"player{i}", riotIdTagline="EUW",
                                   puuid=f"p{i}", teamPosition="", championId=99, championName="Lux",
                                   kills=2, deaths=1, goldEarned=6000, win=True,
                                   challenges=defaultdict(int, snowballsHit=7)) for i in range(10)]
            self.match_detail = {"info": {
                "participants": players, "gameCreation": 1700000000000, "gameDuration": 600,
                "teams": [{"objectives": defaultdict(lambda: {"kills": 0})} for _ in range(2)],
            }}

        async def save_data(self):
            self.kda_save = self.thisKDA
            params.append(self._get_match_params())

        async def get_theme(self):
            color = (15, 30, 45)
            return (color,) * 4 + (dict.fromkeys(range(1, 11), color),) + (color,) * 11

    def read(sql, **kwargs):
        if sql.startswith("SELECT tracker.discord"):
            return {0: {"discord": 1}}
        if "SELECT 1 FROM matchs" in sql:
            return pd.DataFrame()
        assert "WHERE matchs.mode = 'ARAM MAYHEM'" in sql
        return pd.DataFrame({"season": [17], "discord": [1]}).T

    checks = Mock()
    handler = method("_build_recap", MatchLol=Match, timer=lambda fn: fn, lire_bdd_perso=read,
                     get_stat_null_rules=dict, RecordsCollector=Mock(), records_check3=checks,
                     _get_current_teamfight_records=lambda match: {}, get_data_bdd=MagicMock(),
                     rgb_to_discord=lambda *rgb: 0, load_account_preferences=Mock(),
                     add_featured_records=lambda embed, *a, **k: embed, save_record_snapshot=Mock(return_value=False),
                     make_match_buttons=Mock(), add_recap_analysis=Mock())
    embed, mode, png, *_ = asyncio.run(handler(None, 1, "player0", "EUW", 0, True,
                                                image_path=str(tmp_path / "mayhem"), insights=False))
    assert mode == params[0]["mode"] == "ARAM MAYHEM" and "ARAM Mayhem" in embed.title
    assert all(params[0][key] is None for key in ("tier", "rank", "lp"))
    assert any(c.kwargs["category"] == "snowball" and c.kwargs["result_category_match"] == 7
               for c in checks.call_args_list)
    assert png.startswith(b"\x89PNG")
    image.get_data_bdd.assert_not_called()
    image.lire_bdd.assert_not_called()
    image.getRanks.assert_not_awaited()
    assert all(c.args[0] != "tier" for c in image.get_image.await_args_list)
    assert all("ranked_aram" not in c.args[0] and "lp" not in c.args[0] for c in writes.call_args_list)
