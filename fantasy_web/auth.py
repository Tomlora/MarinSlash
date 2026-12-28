"""Connexion Discord. Le navigateur ne reçoit qu'un identifiant de session éphémère."""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlencode, urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from interactions.client.errors import HTTPException

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Config:
    origin: str
    client_id: str
    secret: str = field(repr=False)
    guilds: tuple[int, ...]

    @classmethod
    def from_env(cls):
        origin = os.environ["FANTASY_WEB_URL"].strip().rstrip("/")
        url = urlsplit(origin)
        local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
        if (url.scheme != "https" and not local) or not url.hostname or url.username or url.path or url.query or url.fragment:
            raise ValueError("FANTASY_WEB_URL doit être une origine HTTPS ou une adresse locale.")
        guilds = tuple(int(g) for g in os.environ["FANTASY_WEB_GUILDS"].split(","))
        client_id = os.getenv("FANTASY_WEB_CLIENT_ID") or os.environ["bot_marin"]
        secret = os.environ["FANTASY_WEB_CLIENT_SECRET"]
        if not client_id.isdecimal() or not secret or not all(g > 0 for g in guilds):
            raise ValueError("Configuration OAuth2 Fantasy incomplète.")
        return cls(origin, client_id, secret, guilds)

    @property
    def callback(self):
        return self.origin + "/connexion/discord"


@dataclass
class Session:
    user: int
    guilds: dict[int, float]
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    flash: str = ""


class Store:
    """Stockage borné en mémoire, avec expiration absolue et révocation à la déconnexion."""
    def __init__(self, ttl):
        self.ttl = ttl
        self.items = {}

    def add(self, data):
        now = monotonic()
        while self.items:
            first = next(iter(self.items))
            if len(self.items) < 2048 and self.items[first][0] > now:
                break
            self.items.pop(first)
        key = secrets.token_urlsafe(32)
        self.items[key] = (now + self.ttl, data)
        return key

    def get(self, key, *, consume=False):
        expiry, data = (self.items.pop if consume else self.items.get)(key, (0, None))
        if monotonic() < expiry:
            return data
        self.items.pop(key, None)
        return None


async def identity(config, code):
    async with ClientSession(timeout=ClientTimeout(total=10), raise_for_status=True) as client:
        async with client.post("https://discord.com/api/oauth2/token", data={
            "client_id": config.client_id, "client_secret": config.secret,
            "grant_type": "authorization_code", "code": code, "redirect_uri": config.callback,
        }, allow_redirects=False) as response:
            token = (await response.json())["access_token"]
        async with client.get("https://discord.com/api/v10/users/@me",
                              headers={"Authorization": f"Bearer {token}"}, allow_redirects=False) as response:
            return int((await response.json())["id"])


def valid_member(member):
    return member and not member.bot and not getattr(member, "pending", False)


class Auth:
    def __init__(self, bot, config):
        self.bot = bot
        self.config = config
        self.pending = Store(300)
        self.sessions = Store(8 * 3600)
        self.secure = config.origin.startswith("https://")
        self.cookie = "__Host-marin" if self.secure else "marin"

    def set_cookie(self, response, name, value, ttl):
        response.set_cookie(name, value, max_age=ttl, httponly=True, secure=self.secure, samesite="Lax", path="/")

    async def login(self, request):
        state = secrets.token_urlsafe(32)
        # Seulement un chemin interne connu peut être mémorisé.
        dest = request.query.get("ligue", "")
        path = "/"
        if dest.isdecimal() and len(dest) <= 18:
            view = "draft" if request.query.get("vue") == "draft" else "echanges"
            path = f"/ligues/{int(dest)}/{view}"
        key = self.pending.add((state, path))
        query = urlencode(dict(client_id=self.config.client_id, response_type="code", scope="identify",
                               redirect_uri=self.config.callback, state=state))
        response = web.HTTPFound("https://discord.com/oauth2/authorize?" + query)
        self.set_cookie(response, self.cookie + "-oauth", key, self.pending.ttl)
        raise response

    async def callback(self, request):
        pending = self.pending.get(request.cookies.get(self.cookie + "-oauth"), consume=True)
        args = request.query
        if (not pending or not args.get("code") or args.get("iss", "https://discord.com") != "https://discord.com"
                or not secrets.compare_digest(pending[0].encode(), args.get("state", "").encode())):
            raise web.HTTPForbidden(text="Connexion annulée ou expirée. Reviens à l’accueil.")
        try:
            user = await identity(self.config, args["code"])
            guilds = {}
            for gid in self.config.guilds:
                guild = self.bot.get_guild(gid)
                if guild and valid_member(await guild.fetch_member(user, force=True)):
                    guilds[gid] = monotonic()
        except (ClientError, asyncio.TimeoutError, HTTPException, ValueError, KeyError, TypeError):
            raise web.HTTPServiceUnavailable(text="Connexion Discord indisponible. Réessaie dans un instant.")
        if not guilds:
            raise web.HTTPForbidden(text="Aucun serveur Fantasy accessible avec ce compte Discord.")
        self.sessions.get(request.cookies.get(self.cookie), consume=True)
        key = self.sessions.add(Session(user, guilds))
        response = web.HTTPSeeOther(pending[1])
        # Le navigateur exige Secure et Path=/ même pour supprimer un cookie __Host-.
        self.set_cookie(response, self.cookie + "-oauth", "", 0)
        self.set_cookie(response, self.cookie, key, self.sessions.ttl)
        raise response

    async def guild(self, session, gid):
        guild = self.bot.get_guild(gid) if gid in session.guilds else None
        if guild:
            member = guild.get_member(session.user)
            if not member or monotonic() - session.guilds[gid] > 300:
                try:
                    member = await guild.fetch_member(session.user, force=True)
                    session.guilds[gid] = monotonic()
                except (HTTPException, asyncio.TimeoutError, ClientError):
                    raise web.HTTPServiceUnavailable(text="Impossible de vérifier ton accès Discord.")
            if valid_member(member):
                return guild
        session.guilds.pop(gid, None)
        raise web.HTTPForbidden(text="Ce serveur n’est plus accessible avec ton compte Discord.")

    def session(self, request):
        return self.sessions.get(request.cookies.get(self.cookie))

    async def form(self, request, session):
        def refuse(reason, message):
            # Ne jamais journaliser les cookies, l’URL complète ni les champs du formulaire.
            LOGGER.warning("Fantasy · POST %s refusé (403) · %s", request.match_info.route.resource.canonical, reason)
            raise web.HTTPForbidden(text=message)

        if not session:
            refuse("session absente ou expirée", "Session expirée. Reconnecte-toi.")
        origin = request.headers.get("Origin")
        if origin is not None and origin != self.config.origin:
            refuse("origine nulle" if origin == "null" else "origine différente de FANTASY_WEB_URL",
                   "Origine du formulaire invalide. Rouvre le site à son adresse officielle et réessaie.")
        if request.content_type != "application/x-www-form-urlencoded":
            raise web.HTTPUnsupportedMediaType()
        form = await request.post()
        if not secrets.compare_digest(session.csrf.encode(), form.get("csrf", "").encode()):
            refuse("jeton CSRF absent ou invalide", "Formulaire expiré. Actualise la page.")
        return form

    async def logout(self, request):
        await self.form(request, self.session(request))
        self.sessions.get(request.cookies.get(self.cookie), consume=True)
        response = web.HTTPSeeOther("/")
        self.set_cookie(response, self.cookie, "", 0)
        raise response
