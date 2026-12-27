from __future__ import annotations

import asyncio
import logging
import re
from io import BytesIO
from fonctions.fantasy import cards, management
from fonctions.fantasy.service import get_league, FantasyServiceError
from interactions import SlashCommandOption, OptionType

import interactions
from interactions import Extension, IntervalTrigger, SlashContext, Task, listen, slash_command
from sqlalchemy import text

from fonctions.fantasy.automation import LABELS, refresh
from fonctions.fantasy import events
from fonctions.fantasy.display import stamp
from fonctions.fantasy.database import get_engine, schema_issues
from fonctions.reliability import Incident, delivery

LOGGER = logging.getLogger(__name__)


def diagnostic():
    issues = schema_issues()
    if issues:
        details = "\n".join(f"• {issue}" for issue in issues[:15])
        return "❌ **Schéma Fantasy incomplet**\n" + details + "\nRelance `/fantasy_update_db`."
    with get_engine().connect() as conn:
        counts = conn.execute(
            text("""
            SELECT (SELECT count(*) FROM fantasy.league) AS leagues,
                   (SELECT count(*) FROM fantasy.season) AS seasons,
                   (SELECT count(*) FROM fantasy.manager) AS managers,
                   (SELECT count(*) FROM fantasy.pro_team WHERE active) AS teams,
                   (SELECT count(*) FROM fantasy.pro_player WHERE active) AS players,
                   (SELECT count(*) FROM fantasy.match_schedule) AS series,
                   (SELECT count(*) FROM fantasy.game) AS games
        """)
        ).one()
        jobs = conn.execute(
            text("""
            SELECT kind,last_success_at,last_error FROM fantasy.sync_job ORDER BY kind
        """)
        ).all()
    lines = [
        "✅ **Schéma Fantasy compatible**",
        f"{counts.leagues} ligues · {counts.seasons} saisons · {counts.managers} managers",
        f"{counts.teams} équipes actives · {counts.players} joueurs actifs",
        f"{counts.series} séries · {counts.games} manches importées",
        "\n**Dernier succès**",
    ]
    for job in jobs:
        at = stamp(job.last_success_at, "R") if job.last_success_at else "en attente"
        error = f" · ⚠️ {job.last_error[:240]}" if job.last_error else ""
        lines.append(f"{LABELS[job.kind]} · {at}{error}")
    return "\n".join(lines)


class FantasyAdmin(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot
        self.sync_lock = asyncio.Lock()
        self.clock_lock = asyncio.Lock()

    @listen()
    async def on_startup(self):
        self.tick.start()
        self.refresh_fantasy.start()
        await self.refresh_fantasy()

    async def publish(self, notice, destination, targets):
        mentions = interactions.AllowedMentions(users=targets[-1:])

        async def send(**kwargs):
            identity = delivery("fantasy", notice.season_id, notice.event_key, notice.created_at.timestamp())
            return await destination.send(**kwargs, **identity)

        if not notice.event_key.startswith(("recap:", "revision:")):
            return await send(content=notice.body, allowed_mentions=mentions)
        image = None
        old = None
        try:
            board, n, old = await asyncio.to_thread(events.recap_details, notice)
            if board:
                names = cards.names_for(self.bot, notice.guild_id, board)
                image = await asyncio.to_thread(cards.results, board, n, names)
        except Exception:
            LOGGER.exception("Carte de résultats indisponible")

        def payload():
            args = dict(content=notice.body, allowed_mentions=mentions)
            if image:
                args["file"] = interactions.File(BytesIO(image), file_name="fantasy-resultats.png")
            return args

        if old:
            try:
                message = await destination.fetch_message(old, force=True)
                if message:
                    await message.edit(**payload(), attachments=[])
                    return message
            except (interactions.errors.NotFound, interactions.errors.Forbidden):
                pass
        try:
            return await send(**payload())
        except interactions.errors.Forbidden:
            if not image:
                raise
            return await send(content=notice.body, allowed_mentions=mentions)

    async def dispatch_notice(self, notice):
        if notice.private_user:
            destination = await self.bot.fetch_user(notice.private_user)
        else:
            destination = await self.bot.fetch_channel(notice.channel_id)
            if getattr(getattr(destination, "guild", None), "id", None) != notice.guild_id:
                raise Incident("unavailable")
        if not destination:
            raise Incident("unavailable")
        if not await asyncio.to_thread(events.still_pending, notice):
            return None
        targets = re.findall(r"<@(\d+)>", notice.body) if notice.event_key.startswith("pick:") else []
        sent = await self.publish(notice, destination, targets)
        if not sent or not sent.id:
            raise Incident("unconfirmed")
        return int(sent.id)

    async def deliver_notice(self, notice):
        try:
            # La résolution et l'envoi doivent tenir dans le bail de deux minutes.
            message_id = await asyncio.wait_for(self.dispatch_notice(notice), timeout=90)
        except interactions.errors.Forbidden:
            reason = "forbidden"
        except interactions.errors.NotFound:
            reason = "unavailable"
        except Incident as exc:
            reason = str(exc)
        except Exception as exc:
            reason = type(exc).__name__
        else:
            if message_id:
                await asyncio.to_thread(events.delivered, notice, message_id)
            return
        LOGGER.warning(
            "Annonce Fantasy %s · tentative %s · %s", notice.event_key, notice.attempt_count, reason
        )
        await asyncio.to_thread(events.failed, notice, reason)

    @Task.create(IntervalTrigger(seconds=10))
    async def tick(self):
        if self.clock_lock.locked():
            return
        async with self.clock_lock:
            try:
                await asyncio.to_thread(events.advance_turns)
            except Exception:
                LOGGER.exception("Horloge Fantasy")
            await self.process_notices()

    async def process_notices(self):
        # Réserver au dernier moment, pour que les messages suivants ne
        # perdent pas leur bail pendant un envoi lent.
        for _ in range(12):
            try:
                notices = await asyncio.to_thread(events.take_notices, limit=1)
                if not notices:
                    return
                await self.deliver_notice(notices[0])
            except Exception:
                LOGGER.exception("File des notifications Fantasy indisponible")
                return

    @Task.create(IntervalTrigger(minutes=15))
    async def refresh_fantasy(self):
        if self.sync_lock.locked():
            return
        async with self.sync_lock:
            try:
                await refresh()
                await asyncio.to_thread(events.review_all)
            except Exception:
                LOGGER.exception("Synchronisation Fantasy indisponible")

    @slash_command(
        name="fantasy_alertes",
        description="Recevoir les incidents Fantasy dans ce salon",
        default_member_permissions=interactions.Permissions.ADMINISTRATOR,
        options=[
            SlashCommandOption(name="activer", type=OptionType.BOOLEAN, description="Utiliser ce salon")
        ],
    )
    async def supervise(self, ctx: SlashContext, activer: bool):
        if not ctx.guild_id or not ctx.author.has_permission(interactions.Permissions.ADMINISTRATOR):
            return await ctx.send("Action réservée aux administrateurs.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        await ctx.send(
            await asyncio.to_thread(
                events.set_monitor, int(ctx.guild_id), int(ctx.channel_id) if activer else None
            ),
            ephemeral=True,
        )

    @slash_command(
        name="fantasy_reprise",
        description="Transférer une ligue dont le propriétaire a quitté le serveur",
        default_member_permissions=interactions.Permissions.ADMINISTRATOR,
        options=[
            SlashCommandOption(
                name="league_id", type=OptionType.INTEGER, description="Numéro de ligue", min_value=1
            ),
            SlashCommandOption(
                name="manager", type=OptionType.USER, description="Manager inscrit et présent"
            ),
        ],
    )
    async def recover(self, ctx: SlashContext, league_id: int, manager):
        if not ctx.guild_id or not ctx.author.has_permission(interactions.Permissions.ADMINISTRATOR):
            return await ctx.send("Action réservée aux administrateurs.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        try:
            keys = dict(league_id=league_id, guild_id=int(ctx.guild_id))
            league = await asyncio.to_thread(get_league, **keys)
            old = league.owner_discord_id
            if await self.bot.fetch_member(old, ctx.guild_id, force=True) is not None:
                raise FantasyServiceError("Le propriétaire est toujours sur le serveur.")
            new = await self.bot.fetch_member(manager.id, ctx.guild_id, force=True)
            if not new or new.bot:
                raise FantasyServiceError("Choisis un membre du serveur.")
            body = await asyncio.to_thread(
                management.recover, **keys, old_owner=old, successor=int(new.id), admin=int(ctx.author_id)
            )
        except FantasyServiceError as exc:
            body = str(exc)
        except Exception:
            LOGGER.exception("Reprise indisponible")
            body = "Vérification indisponible. Réessaie ultérieurement."
        await ctx.send(body, ephemeral=True)

    @slash_command(
        name="fantasy_update_db",
        description="[Admin] Actualise les horaires, les scores et les effectifs 2027",
        default_member_permissions=interactions.Permissions.ADMINISTRATOR,
    )
    async def fantasy_update_db(self, ctx: SlashContext):
        if self.sync_lock.locked():
            return await ctx.send("Synchronisation Fantasy en cours.", ephemeral=True)
        async with self.sync_lock:
            await ctx.defer(ephemeral=True)
            try:
                lines = await refresh(force=True)
            except Exception:
                LOGGER.exception("Synchronisation Fantasy indisponible")
                return await ctx.send(
                    "Synchronisation impossible. Vérifie `/fantasy_db_status`.", ephemeral=True
                )
        await ctx.send("**Fantasy 2027 · Leaguepedia**\n" + "\n".join(lines), ephemeral=True)

    @slash_command(
        name="fantasy_db_status",
        description="[Admin] Diagnostique le schéma PostgreSQL Fantasy",
        default_member_permissions=interactions.Permissions.ADMINISTRATOR,
    )
    async def fantasy_db_status(self, ctx: SlashContext):
        await ctx.defer(ephemeral=True)
        try:
            message = await asyncio.to_thread(diagnostic)
        except Exception:
            LOGGER.exception("Diagnostic Fantasy impossible")
            message = "❌ PostgreSQL indisponible. Consulte les journaux du bot."
        await ctx.send(message, ephemeral=True)


def setup(bot):
    FantasyAdmin(bot)
