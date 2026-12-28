"""Serveur Python facultatif de Marin, hébergé dans la boucle aiohttp du bot."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp import web
from interactions import ChannelType, Permissions
from jinja2 import Environment, FileSystemLoader, select_autoescape

from fonctions.fantasy import database, service
from fonctions.fantasy.service import FantasyServiceError
from . import actions, views
from .auth import Auth, Config, valid_member

ROOT = Path(__file__).parent
PARIS = ZoneInfo("Europe/Paris")
LOGGER = logging.getLogger(__name__)
PAGES = {"equipe": "Effectif", "marche": "Marché", "echanges": "Échanges",
         "classement": "Classement", "calendrier": "Calendrier", "joueurs": "Joueurs",
         "bilan": "Bilans", "draft": "Draft", "gestion": "Gestion"}
TEMPLATES = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(),
                        trim_blocks=True, lstrip_blocks=True)


def date_text(at, short=False):
    fmt = "%d/%m · %H h %M" if short else "%d/%m/%Y · %H h %M"
    return at.astimezone(PARIS).strftime(fmt) if at else "À confirmer"


def plain(value, names):
    # Du texte brut soumis à l’échappement Jinja, même pour les pseudos et journaux.
    value = re.sub(r"<t:(\d{1,10}):\w>", lambda m: date_text(datetime.fromtimestamp(int(m[1]), PARIS)), str(value))
    value = re.sub(r"<@!?(\d{1,19})>", lambda m: names.get(int(m[1]), "Manager · " + m[1][-4:]), value)
    return value.replace("**", "").replace(chr(96), "")


TEMPLATES.filters.update(date=date_text, plain=plain)
TEMPLATES.globals.update(statuses=views.STATUS, roles=views.ROLES, reports=views.REPORTS)


def render(template, **context):
    html = TEMPLATES.get_template(template + ".html").render(**context)
    return web.Response(text=html, content_type="text/html")


def picture(data):
    return web.Response(body=data, content_type="image/png",
                        headers={"Content-Disposition": 'inline; filename="marin-fantasy.png"'})


def error_location(exc):
    # Les messages d’erreur peuvent contenir du SQL, des paramètres OAuth ou des données privées.
    frames = traceback.walk_tb(exc.__traceback__)
    return " > ".join(f"{Path(frame.f_code.co_filename).name}:{line} {frame.f_code.co_name}"
                      for frame, line in frames if frame.f_globals.get("__name__", "").startswith("fantasy_web"))


@web.middleware
async def protect(request, handler):
    try:
        response = await handler(request)
    except web.HTTPRedirection as exc:
        response = exc
    except (web.HTTPClientError, web.HTTPServerError) as exc:
        response = render("error", message=exc.text if exc.content_type == "text/plain" else "Page indisponible.")
        response.set_status(exc.status)
    except FantasyServiceError as exc:
        response = render("error", message=str(exc))
        response.set_status(400)
    except Exception as exc:
        view = request.match_info.get("view")
        route = view if view in PAGES else getattr(request.match_info.route.resource, "canonical", "inconnue")
        LOGGER.error("Site Fantasy · %s %s · %s · %s", request.method, route, type(exc).__name__, error_location(exc))
        response = render("error", message="Le site est momentanément indisponible. Réessaie dans un instant.")
        response.set_status(503)
    response.headers.update({
        "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                   "form-action 'self'; object-src 'none'",
        # no-referrer rend Origin nul sur les POST HTML, même vers le site lui-même.
        # Garder les redirections (notamment OAuth) sans référent.
        "Referrer-Policy": "no-referrer" if isinstance(response, web.HTTPRedirection) else "same-origin",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
    })
    if isinstance(response, web.HTTPRedirection):
        raise response
    return response


async def channels_for(bot, guild, member):
    """Un défaut du cache Discord ne doit bloquer que les salons non vérifiables."""
    try:
        marin = guild.me
        if marin is None:
            marin = await asyncio.wait_for(guild.fetch_member(bot.user.id, force=True), timeout=3)
        if not marin or not member:
            LOGGER.warning("Fantasy · Gestion · membre Discord indisponible")
            return {}
        # interactions.py a besoin du rôle @everyone pour calculer les droits de base.
        if guild.default_role is None:
            await asyncio.wait_for(guild.fetch_role(guild.id), timeout=3)
            if guild.default_role is None:
                LOGGER.warning("Fantasy · Gestion · rôle @everyone indisponible")
                return {}
        channels = guild.channels or ()
    except Exception as exc:
        LOGGER.warning("Fantasy · Gestion · salons indisponibles · %s · %s", type(exc).__name__, error_location(exc))
        return {}

    allowed = {}
    required = Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES
    first_error = None
    for channel in channels:
        try:
            if channel.type != ChannelType.GUILD_TEXT:
                continue
            rights = (member.channel_permissions(channel), marin.channel_permissions(channel))
            if all(p & required == required for p in rights):
                allowed[int(channel.id)] = channel.name
        except Exception as exc:
            if first_error is None:
                first_error = (type(exc).__name__, error_location(exc))
    if first_error:
        LOGGER.warning("Fantasy · Gestion · droits de salon indisponibles · %s · %s", *first_error)
    return allowed


class Website:
    def __init__(self, bot, config):
        self.auth = Auth(bot, config)
        self.capacity = asyncio.Semaphore(4)

    async def work(self, fn, *args, **kwargs):
        # Ne pas bloquer le heartbeat Discord ni saturer le pool SQL avec les lectures web.
        async with self.capacity:
            return await asyncio.to_thread(fn, *args, **kwargs)

    async def index(self, request):
        session = self.auth.session(request)
        if request.method == "POST":
            form = await self.auth.form(request, session)
            guild_id = actions.number(form, "guild")
            await self.auth.guild(session, guild_id)
            dest, session.flash = await self.work(actions.enter, guild_id, session.user, form)
            raise web.HTTPSeeOther(dest)
        if not session or not session.guilds:
            return render("login")
        gid = actions.number(request.query, "serveur", next(iter(session.guilds)))
        guild = await self.auth.guild(session, gid)
        available = [self.auth.bot.get_guild(g) for g in session.guilds]
        data = await self.work(views.home, gid, session.user)
        flash, session.flash = session.flash, ""
        return render("home", guilds=[g for g in available if g], guild=guild, session=session,
                      me=guild.get_member(session.user), flash=flash, **data)

    async def league(self, request):
        lid = actions.number(request.match_info, "id")
        view = request.match_info["view"]
        session = self.auth.session(request)
        if view not in PAGES and view != "carte":
            raise web.HTTPNotFound()
        form = await self.auth.form(request, session) if request.method == "POST" else None
        if not session:
            return render("login", lid=lid, view=view)
        gid = await self.work(views.guild_for, lid, session.guilds)
        if not gid:
            raise web.HTTPForbidden(text="Ligue inaccessible.")
        guild = await self.auth.guild(session, gid)
        user = session.user
        me = guild.get_member(user)
        keys = dict(guild_id=gid, league_id=lid, discord_user_id=user)
        league = await self.work(service.get_league, guild_id=gid, league_id=lid, viewer=user)
        if league.status not in views.STATUS:
            raise web.HTTPNotFound()
        owner = league.owner_discord_id == user
        names = {}
        for m in league.managers:
            member = guild.get_member(m.discord_user_id)
            names[m.discord_user_id] = member.display_name if member else f"Manager · {str(m.discord_user_id)[-4:]}"
        enrolled = user in names
        base = f"/ligues/{lid}/"
        channels = {}
        if owner and view == "gestion" and (form is None or form.get("action") == "salon"):
            channels = await channels_for(self.auth.bot, guild, me)
        if form is not None:
            if not enrolled:
                raise web.HTTPForbidden(text="Inscris-toi avant de jouer.")
            if form.get("action") == "salon" and form.get("channel") != "0":
                if actions.number(form, "channel") not in channels:
                    raise web.HTTPForbidden(text="Ce salon n’est pas accessible.")
            if form.get("action") in ("remplacer_manager", "transferer"):
                field = "target" if form["action"] == "transferer" else "replacement"
                if not owner or not valid_member(await guild.fetch_member(actions.number(form, field), force=True)):
                    raise web.HTTPForbidden(text="Choisis un membre de ce serveur.")
            try:
                dest, session.flash = await self.work(actions.submit, keys, view, form)
            except FantasyServiceError as exc:
                session.flash = "Opération refusée · " + str(exc)
                dest = view
            raise web.HTTPSeeOther(base + dest if dest else f"/?serveur={gid}")
        if view == "carte":
            if not enrolled:
                raise web.HTTPForbidden(text="Carte réservée aux managers.")
            return picture(await self.work(views.card, keys, request.query, names))
        data = await self.work(views.page_data, view, keys, request.query, league, enrolled)
        tabs = dict(PAGES)
        if league.status != "active" or not enrolled:
            for tab in ("equipe", "marche", "echanges"):
                del tabs[tab]
        if league.status in ("registration", "draft"):
            del tabs["classement"]
        if not enrolled:
            del tabs["gestion"]
        flash, session.flash = session.flash, ""
        return render(view, league=league, names=names, owner=owner, member=enrolled, guild=guild, me=me,
                      user=user, session=session, view=view, tabs=tabs, base=base, query=request.query,
                      flash=flash, channels=channels, **data)


def demo_app(*, standalone=True):
    capacity = asyncio.Semaphore(2)

    async def demo(request):
        async with capacity:
            data = await asyncio.to_thread(views.simulate, request.query)
        if isinstance(data, bytes):
            return picture(data)
        return render("demo", standalone=standalone, **data)

    app = web.Application(client_max_size=16 * 1024, middlewares=[protect])
    app.add_routes([web.get("/demo", demo), web.static("/static", ROOT / "static")])
    return app


def create_app(bot, config):
    site = Website(bot, config)
    app = demo_app(standalone=False)
    app.add_routes([
        web.get("/", site.index), web.post("/", site.index),
        web.get("/connexion", site.auth.login), web.get("/connexion/discord", site.auth.callback),
        web.post("/deconnexion", site.auth.logout),
        web.get("/ligues/{id}/{view}", site.league), web.post("/ligues/{id}/{view}", site.league),
    ])
    return app


def listen_port():
    # Dashboard SW utilise 8501. Ne pas reprendre sa configuration Streamlit.
    port = int(os.getenv("FANTASY_WEB_PORT", "8787"))
    if not 1 <= port <= 65535 or port == 8501:
        raise ValueError("Port Fantasy invalide ou réservé à Dashboard SW (8501). Vérifie FANTASY_WEB_PORT.")
    return port


async def start(bot):
    config = Config.from_env()
    port = listen_port()
    await asyncio.to_thread(database.prepare_season)
    runner = web.AppRunner(create_app(bot, config), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port, reuse_address=False, reuse_port=False).start()
    except OSError as exc:
        await runner.cleanup()
        raise RuntimeError(
            f"Port Fantasy 127.0.0.1:{port} indisponible. Choisis un autre FANTASY_WEB_PORT."
        ) from exc
    except Exception:
        await runner.cleanup()
        raise
    LOGGER.info("Site Fantasy disponible sur 127.0.0.1, port %d", port)
    return runner
