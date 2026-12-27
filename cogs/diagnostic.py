"""État privé et alertes de synchronisation à la demande des administrateurs."""
import asyncio
import logging

import interactions as it
from sqlalchemy.exc import OperationalError, SQLAlchemyError, TimeoutError as PoolTimeout

from fonctions import diagnostic, reliability
from fonctions.gestion_bdd import engine

log = logging.getLogger(__name__)

TASKS = {
    "LoL": ("cogs.leagueoflegends", ("update",)),
    "TFT": ("cogs.tft", ("updatetft",)),
    "Fantasy": ("cogs.fantasy_admin", ("tick", "refresh_fantasy")),
    "Bilan hebdo": ("cogs.weekly", ("publish",)),
}


async def inspect_channel(bot, guild, channel_id, *, cards=False):
    """Résoudre le salon dans sa guilde avant tout envoi ou calcul de droits."""
    if not channel_id:
        return None, "salon non configuré"
    try:
        channel = await bot.fetch_channel(channel_id)
        if not channel or not channel.guild or int(channel.guild.id) != guild:
            return None, "salon inaccessible"
        if channel.type not in (it.ChannelType.GUILD_TEXT, it.ChannelType.GUILD_NEWS):
            return None, "salon textuel requis"
        me = channel.guild.me or await bot.fetch_member(bot.user.id, guild)
        permissions = me.channel_permissions(channel)
        required = {it.Permissions.VIEW_CHANNEL: "voir", it.Permissions.SEND_MESSAGES: "écrire"}
        if cards:
            required.update({it.Permissions.EMBED_LINKS: "intégrer des liens",
                             it.Permissions.ATTACH_FILES: "joindre des fichiers"})
        missing = [label for perm, label in required.items() if perm not in permissions]
        if missing:
            return None, "droits manquants pour " + ", ".join(missing)
        return channel, None
    except Exception:
        return None, "salon ou droits inaccessibles"


async def check(bot, guild):
    report = await asyncio.to_thread(diagnostic.read, engine, guild)
    for label in report.modules:
        module, tasks = TASKS[label]
        extension = bot.get_ext(module)
        if not extension or not all(getattr(extension, task).running for task in tasks):
            report.issues.add(f"{label} · tâche automatique arrêtée")
    destination = None
    problems = 0
    for name, channel_id in report.channels:
        cards = name not in ("Alertes", "Fantasy")
        channel, problem = await inspect_channel(bot, guild, channel_id, cards=cards)
        if problem:
            problems += 1
            report.issues.add(f"{name} · {problem}")
        if name == "Alertes":
            destination = channel
    if report.channels:
        total = len(report.channels)
        report.lines.append(f"Droits Discord · {total - problems}/{total} destinations accessibles")
    return report, destination


class Diagnostic(it.Extension):
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()

    @it.slash_command(
        name="diagnostic", description="Vérifier les suivis du serveur en privé et configurer leurs alertes",
        contexts=[it.ContextType.GUILD], default_member_permissions=it.Permissions.ADMINISTRATOR,
        options=[it.SlashCommandOption(
            name="alertes", type=it.OptionType.BOOLEAN, required=False,
            description="Activer les alertes dans ce salon ou les désactiver pour le serveur",
        )],
    )
    async def status(self, ctx, alertes=None):
        if not ctx.guild_id or not ctx.author.has_permission(it.Permissions.ADMINISTRATOR):
            return await ctx.send("Action réservée aux administrateurs du serveur.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        guild = int(ctx.guild_id)
        try:
            await asyncio.to_thread(diagnostic.prepare, engine)
            if alertes is not None:
                channel_id = int(ctx.channel_id) if alertes else None
                if channel_id:
                    _, problem = await inspect_channel(self.bot, guild, channel_id)
                    if problem:
                        return await ctx.send(f"Activation impossible · {problem}.", ephemeral=True)
                await asyncio.to_thread(diagnostic.configure, engine, guild, channel_id)
            report, _ = await check(self.bot, guild)
            reply = report.message()
        except (OperationalError, PoolTimeout):
            reply = "PostgreSQL indisponible. Les suivis et la configuration des alertes ne peuvent pas être vérifiés."
        except SQLAlchemyError:
            reply = "Lecture PostgreSQL impossible. Vérifie le schéma et les droits du bot."
            log.exception("Lecture du diagnostic du serveur %s", guild)
        await ctx.send(reply, ephemeral=True, allowed_mentions=it.AllowedMentions.none())

    async def notify(self, guild):
        report, destination = await check(self.bot, guild)
        monitor = report.monitor
        if not monitor or not destination or not (message := report.transition()):
            return
        lease = await asyncio.to_thread(diagnostic.reserve, engine, monitor)
        if not lease:
            return
        sent = await asyncio.wait_for(destination.send(
            message, allowed_mentions=it.AllowedMentions.none(),
            **reliability.delivery("alert", guild, monitor.channel_id, monitor.enabled_at, monitor.revision),
        ), timeout=90)
        if not sent or not sent.id:
            log.warning("Confirmation d’alerte absente pour le serveur %s", guild)
            return
        await asyncio.to_thread(diagnostic.acknowledge, engine, monitor, lease, report.issues)

    @it.listen()
    async def on_startup(self):
        # Laisser les autres extensions terminer leurs migrations avant le premier contrôle.
        self.scan.start()

    @it.Task.create(it.IntervalTrigger(minutes=5))
    async def scan(self):
        if self.lock.locked():
            return
        async with self.lock:
            try:
                await asyncio.to_thread(diagnostic.prepare, engine)
                guilds = await asyncio.to_thread(diagnostic.monitored, engine)
            except SQLAlchemyError:
                log.exception("Lecture des abonnements au diagnostic impossible")
                return
            for guild in guilds:
                try:
                    await self.notify(guild)
                except Exception:
                    log.exception("Alerte de diagnostic indisponible pour le serveur %s", guild)


def setup(bot):
    Diagnostic(bot)
