"""Tests HTTP sans Discord, avec le même schéma isolé que les commandes Fantasy."""
import asyncio
import re
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp.test_utils import TestClient, TestServer
from interactions import ChannelType, GuildText, Member, Permissions

import test_fantasy_postgres as fixtures
import test_fantasy_draft_platform as draft_fixtures
from fantasy_web import auth, create_app, listen_port, start, views
from fonctions.fantasy import database, events, service, trades

engine = fixtures.engine
drafted = fixtures.drafted
league = draft_fixtures.league
postgres = pytest.mark.skipif(not fixtures.URL, reason="PostgreSQL fantasy_test non configuré")


class Guild:
    id, name = 1, "Serveur de test"
    default_role = SimpleNamespace(permissions=Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES)
    channels = (
        SimpleNamespace(id=32, name="annonces", type=ChannelType.GUILD_TEXT),
        SimpleNamespace(id=999, name="privé", type=ChannelType.GUILD_TEXT),
    )

    def __init__(self):
        def permissions(channel):
            return Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES if channel.id == 32 else Permissions.NONE

        self.me = SimpleNamespace(channel_permissions=permissions)
        self.members = {
            u: SimpleNamespace(id=u, display_name=n, bot=False, pending=False, channel_permissions=permissions)
            for u, n in [(7, "Atlas"), (8, "Lyra"), (9, "Orion")]
        }

    def get_member(self, uid):
        return self.members.get(uid)

    async def fetch_member(self, uid, *, force):
        assert force
        return self.get_member(uid)


def site(monkeypatch, guild=None, *, origin="http://127.0.0.1:8787"):
    guild = guild or Guild()
    bot = SimpleNamespace(get_guild=lambda i: guild if i == 1 else None)

    async def identity(config, code):
        return int(code)

    monkeypatch.setattr(auth, "identity", identity)
    return create_app(bot, auth.Config(origin, "123", "test", (1,)))


async def begin(client, path="/connexion"):
    response = await client.get(path, allow_redirects=False)
    assert response.status == 302
    assert response.headers["Referrer-Policy"] == "no-referrer"
    args = parse_qs(urlsplit(response.headers["Location"]).query)
    assert args["scope"] == ["identify"]
    assert args["redirect_uri"] == ["http://127.0.0.1:8787/connexion/discord"]
    return args["state"][0]


async def login(client, uid, path="/connexion"):
    state = await begin(client, path)
    result = await client.get(f"/connexion/discord?code={uid}&state={state}", allow_redirects=False)
    assert result.status == 303
    return result.headers["Location"]


async def page(client, path):
    response = await client.get(path)
    body = await response.text()
    assert response.status == 200, (path, body[:1000])
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Referrer-Policy"] == "same-origin"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    return body


def csrf(html):
    return re.search(r'name="csrf" value="([^"]+)"', html)[1]


def test_settings_and_expiry(monkeypatch):
    monkeypatch.setenv("FANTASY_WEB_URL", "http://unsafe.example.com")
    with pytest.raises(ValueError):
        auth.Config.from_env()
    monkeypatch.setenv("FANTASY_WEB_URL", "https://fantasy.example.org/")
    monkeypatch.setenv("FANTASY_WEB_GUILDS", "1, 2")
    monkeypatch.setenv("FANTASY_WEB_CLIENT_ID", "123")
    monkeypatch.setenv("FANTASY_WEB_CLIENT_SECRET", "test")
    assert auth.Config.from_env().guilds == (1, 2)
    store = auth.Store(0)
    assert store.get(store.add("session")) is None


def test_site_never_shares_streamlit_or_an_occupied_port(monkeypatch):
    monkeypatch.delenv("FANTASY_WEB_PORT", raising=False)
    monkeypatch.setenv("STREAMLIT_SERVER_PORT", "8501")
    assert listen_port() == 8787
    monkeypatch.setenv("FANTASY_WEB_PORT", "8501")
    with pytest.raises(ValueError, match="Dashboard SW"):
        listen_port()
    monkeypatch.setattr(database, "prepare_season", lambda: None)
    monkeypatch.setattr(auth.Config, "from_env", lambda: auth.Config("https://example.org", "1", "test", (1,)))

    async def scenario():
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            port = other.getsockname()[1]
            monkeypatch.setenv("FANTASY_WEB_PORT", str(port))
            with pytest.raises(RuntimeError, match=f"127.0.0.1:{port}"):
                await start(None)
            assert other.getsockname()[1] == port
        runner = await start(None)
        try:
            assert runner.addresses == [("127.0.0.1", port)]
        finally:
            await runner.cleanup()

    asyncio.run(scenario())


def test_sign_in_and_demo(monkeypatch):
    async def scenario():
        async with TestClient(TestServer(site(monkeypatch))) as client:
            assert "Connexion avec Discord" in await page(client, "/ligues/1/draft")
            assert "Ligue Horizon" in await page(client, "/demo?managers=8&journees=5")
            for kind in ("resultats", "equipe"):
                image = await client.get("/demo?carte=" + kind)
                assert image.content_type == "image/png" and (await image.read()).startswith(b"\x89PNG")
            assert (await client.get("/demo?managers=99")).status == 400
            state = await begin(client)
            assert (await client.get("/connexion/discord?code=7&state=invalide")).status == 403
            assert (await client.get(f"/connexion/discord?code=7&state={state}")).status == 403
            state = await begin(client)
            assert (await client.get(f"/connexion/discord?code=42&state={state}")).status == 403
            assert await login(client, 7, "/connexion?ligue=1&vue=draft") == "/ligues/1/draft"
            assert (await client.post("/", data={"guild": "1", "action": "creer"})).status == 403
            assert (await client.post("/deconnexion", data={"csrf": "fausse"})).status == 403

    asyncio.run(scenario())


def test_forms_behind_https_proxy(monkeypatch, caplog):
    origin = "https://fantasy.example.org"
    monkeypatch.setattr(views, "home", lambda guild, user: dict(leagues=[], cal={"pool": {}}))

    async def scenario():
        async with TestClient(TestServer(site(monkeypatch, origin=origin))) as client:
            # Le proxy termine TLS. Rejouer les cookies Secure sur sa liaison HTTP locale.
            start = await client.get("/connexion", allow_redirects=False)
            state = parse_qs(urlsplit(start.headers["Location"]).query)["state"][0]
            oauth = "__Host-marin-oauth"
            callback = await client.get("/connexion/discord", params={"code": "7", "state": state},
                                        cookies={oauth: start.cookies[oauth].value}, allow_redirects=False)
            assert callback.status == 303 and callback.headers["Referrer-Policy"] == "no-referrer"
            assert callback.cookies[oauth]["secure"] and callback.cookies[oauth]["max-age"] == "0"
            key = callback.cookies["__Host-marin"].value
            cookies = {"__Host-marin": key}
            home = await client.get("/", cookies=cookies)
            assert home.headers["Referrer-Policy"] == "same-origin"
            token = csrf(await home.text())

            async def submit(path, source=origin, value=token):
                return await client.post(path, headers={"Origin": source}, cookies=cookies,
                                         data={"csrf": value}, allow_redirects=False)

            for source in ("null", "https://autre.example.org"):
                result = await submit("/?code=prive", source)
                assert result.status == 403 and "Origine du formulaire invalide" in await result.text()
            assert (await submit("/deconnexion", value="incorrect")).status == 403
            logout = await submit("/deconnexion")
            assert logout.status == 303
            deleted = logout.cookies["__Host-marin"]
            assert deleted["secure"] and deleted["path"] == "/" and deleted["max-age"] == "0"
            expired = await submit("/ligues/1/draft")
            assert expired.status == 403 and "Session expirée" in await expired.text()
            assert "origine nulle" in caplog.text and "origine différente" in caplog.text
            assert "jeton CSRF" in caplog.text and "session absente ou expirée" in caplog.text
            assert all(secret not in caplog.text for secret in (token, key, "code=prive", "incorrect"))

    asyncio.run(scenario())


@postgres
def test_management_with_incomplete_discord_cache(monkeypatch, league, caplog):
    guild = Guild()
    guild.default_role = None
    guild.roles = []
    guild.is_owner = lambda member: member.id == 7
    guild.fetch_role = AsyncMock(side_effect=asyncio.TimeoutError)
    bot = SimpleNamespace(cache=SimpleNamespace(get_guild=lambda gid: guild))
    guild.me = Member(client=bot, id=42, guild_id=1, nick="Marin", bot=True)
    guild.members[7] = Member(client=bot, id=7, guild_id=1, nick="Atlas")
    guild.channels = [GuildText(client=bot, id=123, name="annonces", guild_id=1, type=ChannelType.GUILD_TEXT)]

    async def scenario():
        path = f"/ligues/{league['league_id']}/gestion"
        async with TestClient(TestServer(site(monkeypatch, guild))) as client:
            await login(client, 7)
            body = await page(client, path)
            assert "Participants" in body and "Gérer les invitations" in body
            assert "#annonces" not in body and "/fantasy gestion salon" in body
            assert "Salon actuel indisponible" in body
            fields = dict(csrf=csrf(body), action="salon", channel="123")
            assert (await client.post(path, data=fields)).status == 403
            assert "TimeoutError" in caplog.text

            async def refresh(role_id):
                assert role_id == guild.id
                guild.default_role = Guild.default_role
                return guild.default_role

            guild.fetch_role = AsyncMock(side_effect=refresh)
            body = await page(client, path)
            guild.fetch_role.assert_awaited_once()
            assert 'value="123" selected>#annonces' in body
            assert (await client.post(path, data=fields)).status == 200
            guild.fetch_role.assert_awaited_once()

    asyncio.run(scenario())


@postgres
def test_management_skips_only_unverified_channels(monkeypatch, league, caplog):
    guild = Guild()
    guild.channels += (
        SimpleNamespace(id=123, name="confidentiel", type=ChannelType.GUILD_TEXT),
        SimpleNamespace(id=444, name="vocal", type=ChannelType.GUILD_VOICE),
    )

    def permissions(channel):
        if channel.id == 123:
            raise AttributeError("contenu confidentiel")
        return int(Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES)

    guild.me.channel_permissions = permissions

    async def scenario():
        path = f"/ligues/{league['league_id']}/gestion"
        async with TestClient(TestServer(site(monkeypatch, guild))) as client:
            await login(client, 7)
            body = await page(client, path)
            assert "#annonces" in body and "Salon actuel indisponible" in body
            assert all(name not in body for name in ("#confidentiel", "#privé", "#vocal"))
            assert "AttributeError" in caplog.text and "confidentiel" not in caplog.text
            fields = dict(csrf=csrf(body), action="salon")
            for value in ("123", "444", "999"):
                assert (await client.post(path, data=dict(fields, channel=value))).status == 403
            assert (await client.post(path, data=dict(fields, channel=""))).status == 400
            result = await client.post(path, data=dict(fields, channel="32"))
            assert 'value="32" selected>#annonces' in await result.text()

            def unavailable(*args):
                raise RuntimeError("paramètres privés")

            monkeypatch.setattr(views, "page_data", unavailable)
            result = await client.get(path + "?code=secret")
            assert result.status == 503
            assert "GET gestion" in caplog.text and "RuntimeError" in caplog.text
            assert "__init__.py:" in caplog.text
            assert "code=secret" not in caplog.text and "paramètres privés" not in caplog.text

    asyncio.run(scenario())


@postgres
def test_private_league_access_and_forms(monkeypatch, engine):
    async def scenario():
        app = site(monkeypatch)
        async with TestClient(TestServer(app)) as client:
            await login(client, 7)
            token = csrf(await page(client, "/"))
            fields = dict(csrf=token, action="creer", guild="1", name="<script>Test</script>",
                          private="on", owner_discord_id="8")
            assert (await client.post("/", data=fields, headers={"Origin": "https://autre.example"})).status == 403
            assert (await client.post("/", data=dict(fields, guild="2"))).status == 403
            headers = {"Origin": "http://127.0.0.1:8787"}
            result = await client.post("/", data=fields, headers=headers)
            html = await result.text()
            assert result.status == 200 and "&lt;script&gt;" in html and "<script>Test" not in html
            code = re.search("code privé · ([A-Za-z0-9_-]+)", html)[1]
            assert code not in await page(client, "/ligues/1/draft")
            assert service.get_league(league_id=1, guild_id=1).owner_discord_id == 7
            assert "#annonces" in await page(client, "/ligues/1/gestion")
            assert (await client.post("/ligues/1/gestion", data=dict(
                csrf=token, action="salon", channel="999"
            ))).status == 403
            await login(client, 8)
            home = await page(client, "/")
            assert "&lt;script&gt;" not in home
            assert (await client.get("/ligues/1/draft")).status == 400
            join = dict(action="rejoindre", guild="1", league_id="1")
            assert (await client.post("/", data=dict(join, csrf=token))).status == 403
            join.update(csrf=csrf(home))
            assert (await client.post("/", data=join)).status == 400
            assert (await client.post("/", data=dict(join, code=code), headers=headers)).status == 200
            assert "Atlas" in await page(client, "/ligues/1/draft")
            result = await client.post("/ligues/1/gestion", data=dict(csrf=join["csrf"], action="public", confirm="on"))
            assert "Opération refusée" in await result.text()
            await client.post("/deconnexion", data={"csrf": join["csrf"]})
            assert "Connexion avec Discord" in await page(client, "/")

    asyncio.run(scenario())


@postgres
def test_web_draft_through_http(monkeypatch, league):
    service.join_league(**league, discord_user_id=8)
    path = f"/ligues/{league['league_id']}/draft"

    async def scenario():
        async with TestClient(TestServer(site(monkeypatch))) as client:
            await login(client, 7)
            body = await page(client, path)
            assert "Suivant" in body
            assert "Précédent" in await page(client, path + "?page=2")
            token = csrf(body)
            scheduled = dict(csrf=token, action="programmer", platform="web", date="2090-01-12T18:00")
            assert "12/01/2090" in await (await client.post(path, data=scheduled)).text()
            resp = await client.post(path, data=dict(csrf=token, action="lancer", platform="web"))
            assert "Draft web" in await resp.text()
            headers = {"Origin": "http://127.0.0.1:8787"}
            paused = await client.post(path, data=dict(csrf=token, action="pause"), headers=headers)
            assert "En pause" in await paused.text()
            resumed = await client.post(path, data=dict(csrf=token, action="reprendre"), headers=headers)
            assert "Mettre en pause" in await resumed.text()
            board = service.get_draft_board(**league)
            await login(client, board.next_manager.discord_user_id)
            page_before = await page(client, path + "?q=TOP")
            assert 'value="choisir"' in page_before
            pick = dict(csrf=csrf(page_before), action="choisir", name="LEC0TOP", kind="player",
                        draft_id=str(board.draft_id), pick="1")
            assert "rejoint ton équipe" in await (await client.post(path, data=pick)).text()
            assert "Opération refusée" in await (await client.post(path, data=pick)).text()
            assert service.get_draft_board(**league).completed_picks == 1

    asyncio.run(scenario())


@postgres
def test_web_and_discord_live_league(monkeypatch, drafted):
    keys = drafted[0]
    base = f"/ligues/{keys['league_id']}/"
    guild = Guild()
    monkeypatch.setenv("FANTASY_WEB_URL", "https://fantasy.example.org")
    monkeypatch.setenv("FANTASY_WEB_GUILDS", "2")

    async def scenario():
        async with TestClient(TestServer(site(monkeypatch, guild))) as client:
            await login(client, 7)
            token = csrf(await page(client, base + "equipe"))
            for view in ("equipe?manager=8", "echanges", "marche", "calendrier?semaine=0",
                         "classement", "draft", "gestion", "joueurs?nom=LFL0TOP&comparer=LFL1TOP"):
                assert "Atlas" in await page(client, base + view)
            for view in views.REPORTS:
                await page(client, base + "bilan?vue=" + view)
            assert (await client.get(base + "carte")).content_type == "image/png"
            offer = dict(csrf=token, recipient="8", offered="LFL0TOP", requested="LFL1TOP")
            result = await client.post(base + "echanges", data=dict(offer, action="simuler"))
            assert "Simulation privée" in await result.text()
            assert not trades.list_trades(**keys, discord_user_id=7)
            result = await client.post(base + "echanges", data=dict(offer, action="proposer"))
            assert "Atlas propose LFL0TOP" in await result.text()
            row, = trades.list_trades(**keys, discord_user_id=8)
            notice, = events.take_notices()
            assert notice.private_user == 8 and "fantasy.example.org" not in notice.body
            attempt = dict(csrf=token, action="accepted", trade_id=str(row.id), discord_user_id="8")
            assert "Opération refusée" in await (await client.post(base + "echanges", data=attempt)).text()
            trades.resolve(**keys, discord_user_id=8, action="accepted", trade_id=row.id)
            assert "LFL1TOP" in await page(client, base + "equipe")
            guild.members.pop(8)
            transfer = dict(csrf=token, action="transferer", target="8", confirm="on")
            assert (await client.post(base + "gestion", data=transfer)).status == 403
            guild.members.pop(7)
            assert (await client.get(base + "equipe")).status == 403

    asyncio.run(scenario())
