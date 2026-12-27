"""Publication hebdomadaire sur inscription du serveur et consultation à la demande."""
import asyncio
from datetime import datetime, timezone
from io import BytesIO
import logging
import re

import interactions as it

from fonctions import community as data
from fonctions import weekly
from fonctions.gestion_bdd import engine
from fonctions.lol_season import season_activity
from fonctions.reliability import delivery

log = logging.getLogger(__name__)


def selectors(info, window, page=0):
    players = weekly.active(info)
    if not players:
        return []
    part = players[page * 25:(page + 1) * 25]
    if not part:
        raise data.CommunityError("Page indisponible. Relance `/bilan_hebdo`.")
    prefix = f"hebdo:{int(window[0].timestamp())}"
    options = [it.StringSelectOption(label=p.name, value=str(p.id),
                                     description=f"Solo/Duo ×{len(p.games)} · TFT ×{len(p.tft)}")
               for p in part]
    controls = [it.ActionRow(it.StringSelectMenu(
        *options, custom_id=f"{prefix}:detail", placeholder="Détail privé d’un compte"))]
    if len(players) > 25:
        controls.append(it.ActionRow(*[
            it.Button(style=it.ButtonStyle.SECONDARY, label=label, custom_id=f"{prefix}:{dest}",
                      disabled=dest < 0 or dest*25 >= len(players))
            for dest, label in ((page-1, "Précédent"), (page+1, "Suivant"))
        ]))
    return controls


def details(info, window):
    p = info.players[0]
    embed = it.Embed(title=f"{p.name} · Bilan individuel", color=0x63F3CE, description=weekly.caption(window))
    if p.games:
        summary = data.lol_summary(p) + "\n" + data.signed(info.change(p))
        summary += "\n" + " ".join("🟩" if g.victoire else "🟥" for g in p.games[-15:])
        embed.add_field(name="Solo/Duo · forme sur les 15 dernières de la semaine", value=summary, inline=False)
    if p.tft:
        places = " → ".join(str(g.top) for g in p.tft[-15:])
        embed.add_field(name="TFT · derniers placements", value=f"{data.tft_summary(p)}\n{places}", inline=False)
    if not p.games and not p.tft:
        raise data.CommunityError("Aucune partie disponible pour ce joueur sur cette période.")
    return embed


async def report(bot, guild, window):
    async with season_activity():
        info = await asyncio.to_thread(data.read, engine, guild, None, None, window=window)

    def label(user):
        member = bot.get_member(user, guild)
        if member:
            return member.display_name
        return next((p.name for p in info.players if p.owner == user), f"Manager {user}")

    rows = weekly.highlights(info, window[0], label)
    summary = weekly.totals(info)
    if not rows and not weekly.active(info):
        return None
    embed = it.Embed(title="Bilan de la semaine", description=f"{weekly.caption(window)}\n{summary}", color=0x63F3CE)
    for title, who, stat in rows[:15]:
        embed.add_field(name=title[:125], value=f"{who[:135]} · {stat[:80]}", inline=False)
    if len(rows) > 15:
        embed.set_footer(text="Autres classements disponibles dans /fantasy bilan")
    args = dict(embeds=embed, components=selectors(info, window), allowed_mentions=it.AllowedMentions.none())
    try:
        png = await asyncio.to_thread(weekly.card, window, summary, rows)
        args["file"] = it.File(BytesIO(png), file_name="semaine.png")
    except Exception:
        log.exception("Rendu du bilan hebdomadaire")
    return args


async def deliver(destination, **kwargs):
    try:
        return await destination.send(**kwargs)
    except it.errors.Forbidden:
        if "file" not in kwargs:
            raise
        del kwargs["file"]
        return await destination.send(**kwargs)


class Weekly(it.Extension):
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()

    @it.slash_command(name="bilan_hebdo", description="Voir le bilan de la dernière semaine terminée en privé",
                      contexts=[it.ContextType.GUILD], options=[
                          it.SlashCommandOption(name="semaines", type=it.OptionType.INTEGER,
                                               description="1 pour la dernière semaine, 2 pour la précédente…",
                                               required=False, min_value=1, max_value=52)])
    async def preview(self, ctx, semaines=1):
        await ctx.defer(ephemeral=True)
        try:
            window = weekly.period(datetime.now(timezone.utc), semaines)
            args = await report(self.bot, int(ctx.guild_id), window)
            if args:
                return await deliver(ctx, **args, ephemeral=True)
            await ctx.send("Aucune activité enregistrée pour cette semaine.", ephemeral=True)
        except Exception:
            log.exception("Consultation hebdomadaire")
            await ctx.send("Bilan temporairement indisponible.", ephemeral=True)

    @it.component_callback(re.compile(r"^hebdo:\d+:(detail|\d+)$"))
    async def browse(self, ctx):
        await ctx.defer(ephemeral=True)
        try:
            _, at, action = ctx.custom_id.split(":")
            window = weekly.week_bounds(datetime.fromtimestamp(int(at), timezone.utc))
            targets = (int(ctx.values[0]),) if action == "detail" else None
            info = await asyncio.to_thread(data.read, engine, int(ctx.guild_id), None, targets, window=window)
            if targets:
                return await ctx.send(embeds=details(info, window), ephemeral=True)
            await ctx.send(weekly.caption(window), components=selectors(info, window, int(action)), ephemeral=True)
        except data.CommunityError as exc:
            await ctx.send(str(exc), ephemeral=True)
        except Exception:
            log.exception("Navigation du bilan")
            await ctx.send("Détails temporairement indisponibles.", ephemeral=True)

    @it.slash_command(name="config_bilan_hebdo", description="Publier le bilan le lundi à 10 h de Paris dans ce salon",
                      contexts=[it.ContextType.GUILD], default_member_permissions=it.Permissions.ADMINISTRATOR,
                      options=[it.SlashCommandOption(name="activer", type=it.OptionType.BOOLEAN,
                                                    description="Activer ici ou désactiver pour le serveur",
                                                    required=True)])
    async def configure(self, ctx, activer):
        if not ctx.guild_id or not ctx.author.has_permission(it.Permissions.ADMINISTRATOR):
            return await ctx.send("Action réservée aux administrateurs.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        try:
            await asyncio.to_thread(weekly.prepare, engine)
            await asyncio.to_thread(weekly.configure, engine, int(ctx.guild_id), int(ctx.channel_id) if activer else None)
        except Exception:
            log.exception("Paramétrage des bilans")
            return await ctx.send("Configuration impossible. Vérifie les droits PostgreSQL.", ephemeral=True)
        message = ("Bilan activé ici le lundi à 10 h de Paris. Aperçu privé avec `/bilan_hebdo`."
                   if activer else "Publication hebdomadaire désactivée sur ce serveur.")
        await ctx.send(message, ephemeral=True)

    @it.listen()
    async def on_startup(self):
        self.publish.start()
        await self.publish()

    async def publish_one(self, job, window):
        args = await report(self.bot, job.guild_id, window)
        message_id = None
        if args:
            channel = await self.bot.fetch_channel(job.channel_id)
            if not channel or int(channel.guild.id) != job.guild_id:
                raise data.CommunityError("Salon du bilan inaccessible.")
            if not await asyncio.to_thread(weekly.reserved, engine, job):
                return
            sent = await deliver(channel, **args, **delivery("weekly", job.guild_id, window[1]))
            message_id = int(sent.id)
        await asyncio.to_thread(weekly.complete, engine, job, window[1], message_id)

    @it.Task.create(it.IntervalTrigger(minutes=5))
    async def publish(self):
        if self.lock.locked():
            return
        async with self.lock:
            try:
                await asyncio.to_thread(weekly.prepare, engine)
                window = weekly.period(datetime.now(timezone.utc))
                for _ in range(50):
                    job = await asyncio.to_thread(weekly.claim, engine, window[1])
                    if not job:
                        break
                    try:
                        await self.publish_one(job, window)
                    except Exception:
                        log.exception("Bilan non envoyé pour le serveur %s", job.guild_id)
            except Exception:
                log.exception("Planification des bilans hebdomadaires")


def setup(bot):
    Weekly(bot)
