from __future__ import annotations

import asyncio
import logging
import re

import interactions
from interactions import Extension, IntervalTrigger, SlashContext, Task, listen, slash_command
from sqlalchemy import text

from fonctions.fantasy.automation import LABELS, refresh
from fonctions.fantasy import events
from fonctions.fantasy.display import stamp
from fonctions.fantasy.database import get_engine, schema_issues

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

    @Task.create(IntervalTrigger(seconds=10))
    async def tick(self):
        if self.clock_lock.locked():
            return
        async with self.clock_lock:
            try:
                await asyncio.to_thread(events.advance_turns)
                notices = await asyncio.to_thread(events.take_notices)
            except Exception:
                LOGGER.exception("Horloge Fantasy")
                return
            for notice in notices:
                try:
                    if notice.private_user:
                        destination = await self.bot.fetch_user(notice.private_user)
                    else:
                        destination = await self.bot.fetch_channel(notice.channel_id)
                        if not destination or int(destination.guild.id) != notice.guild_id:
                            continue
                    targets = (
                        re.findall(r"<@(\d+)>", notice.body) if notice.event_key.startswith("pick:") else []
                    )
                    await destination.send(
                        notice.body, allowed_mentions=interactions.AllowedMentions(users=targets[-1:])
                    )
                    await asyncio.to_thread(events.delivered, notice)
                except interactions.errors.Forbidden:
                    LOGGER.info("Destination Fantasy inaccessible pour %s", notice.event_key)
                    await asyncio.to_thread(events.delivered, notice)
                except Exception:
                    LOGGER.exception("Annonce Fantasy %s", notice.event_key)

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
