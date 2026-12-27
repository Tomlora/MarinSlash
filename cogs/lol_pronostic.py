"""Calendrier e-sport et pronostics des membres du serveur."""

import asyncio
import logging
import re
from math import ceil

import interactions as ui
from interactions import Extension, IntervalTrigger, SlashContext, Task, listen, slash_command

from fonctions import pronostics as pro
from fonctions.fantasy import automation


LOGGER = logging.getLogger(__name__)
LEAGUES = ("LFL", "LEC", "LCS", "LCK", "LTA")


def options(schedule=False):
    items = [
        ui.SlashCommandOption(
            name="ligue", description="Limiter à un championnat", type=ui.OptionType.STRING, required=False,
            choices=[ui.SlashCommandChoice(name=code, value=code) for code in LEAGUES],
        ),
        ui.SlashCommandOption(name="page", description="Numéro de page", type=ui.OptionType.INTEGER,
                              min_value=1, max_value=10000, required=False),
    ]
    if schedule:
        items.append(ui.SlashCommandOption(
            name="semaines", description="0 cette semaine, 1 la suivante. Par défaut, prochaine semaine jouée",
            type=ui.OptionType.INTEGER, min_value=0, max_value=52, required=False,
        ))
    return items


def team(label):
    return (label or "À confirmer").replace("\n", " ")[:35]


def schedule_lines(matches, now):
    lines = ["Choisis le vainqueur de chaque série. Ton vote reste privé et modifiable avant la clôture."]
    controls = []
    for i, match in enumerate(matches, 1):
        a, b = team(match.team1), team(match.team2)
        status = pro.suspended(match, now)
        time = f"<t:{int(match.starts.timestamp())}:f>"
        if status:
            time += f" · {status}"
        elif match.cutoff < match.starts:
            time += f" · Vote avant <t:{int(match.cutoff.timestamp())}:f>"
        lines.append(f"**{i} · {match.league}** · {time}\n{a}  —  {b}")
        controls.append(ui.ActionRow(*[
            ui.Button(
                style=ui.ButtonStyle.PRIMARY if not status else ui.ButtonStyle.SECONDARY,
                label=f"{i} · {label}", disabled=bool(status),
                custom_id=f"prono:{match.fixture}:{side}:{pro.token(match)}",
            ) for side, label in enumerate((a, b), 1)
        ]))
    return lines, controls


def history_line(match):
    if match.status == "cancelled" or not match.valid:
        result = "Hors classement"
    elif match.status != "completed" or not match.winner:
        result = "En attente"
    else:
        result = "+1 point" if match.pick == match.winner else "0 point"
    return (f"{match.league} · <t:{int(match.starts.timestamp())}:d> · "
            f"{team(match.team1)} — {team(match.team2)}\nTon choix **{team(match.pick)}** · {result}")


def render(view, guild, user, league=None, page=1, weeks=None):
    controls = []
    if view == "cal":
        rows, total, now = pro.calendar(league, page, weeks)
        title, size = "Calendrier et pronostics", pro.CALENDAR_SIZE
        lines, controls = schedule_lines(rows, now)
        empty = "Aucun match à venir pour cette sélection."
    elif view == "mine":
        rows = pro.history(guild, user, league, page)
        total = rows[0].total if rows else 0
        title, size = "Mes pronostics", pro.HISTORY_SIZE
        lines = [history_line(row) for row in rows]
        empty = "Aucun vote ici. Utilise `/competition_lol pronostic` pour jouer."
    else:
        rows = pro.leaderboard(guild, league, page)
        total = rows[0].total if rows else 0
        title, size = "Classement des pronostics", pro.RANKING_SIZE
        lines = ["Un point par série trouvée · séries terminées uniquement"]
        lines.extend(f"**{r.position}.** <@{r.user_id}> · **{r.points}/{r.games}** · "
                     f"{r.points/r.games:.0%}" for r in rows)
        empty = "Aucune série pronostiquée avec un résultat confirmé."
    if not rows:
        return (empty if page == 1 else "Page introuvable. Reviens à la première page."), []
    pages = ceil(total / size)
    if pages > 1:
        prefix = f"prono_page:{view}:{league or '-'}:{weeks if weeks is not None else '-'}"
        controls.append(ui.ActionRow(*[
            ui.Button(style=ui.ButtonStyle.SECONDARY, label=label, disabled=not 1 <= dest <= pages,
                      custom_id=f"{prefix}:{dest}")
            for label, dest in (("Précédent", page-1), ("Suivant", page+1))
        ]))
    header = f"**{title} · {league or 'Toutes les ligues'}** · {page}/{pages}"
    return "\n".join([header, *lines]), controls


class LolPronostic(Extension):
    def __init__(self, bot):
        self.bot = bot
        self.sync_lock = asyncio.Lock()

    @listen()
    async def on_startup(self):
        self.sync_external.start()
        await self.sync_external()

    @Task.create(IntervalTrigger(minutes=30))
    async def sync_external(self):
        if self.sync_lock.locked():
            return
        async with self.sync_lock:
            try:
                await asyncio.to_thread(pro.prepare)
                await pro.refresh_external()
            except Exception:
                LOGGER.exception("Synchronisation des pronostics indisponible")

    @slash_command(name="config_competition_lol", description="Administrer le calendrier e-sport",
                   default_member_permissions=ui.Permissions.ADMINISTRATOR)
    async def config_competition_lol(self, ctx: SlashContext):
        pass

    @config_competition_lol.subcommand("maj", sub_cmd_description="Actualiser le calendrier des matchs")
    async def maj(self, ctx: SlashContext):
        if not ctx.guild_id or not ctx.author.has_permission(ui.Permissions.ADMINISTRATOR):
            return await ctx.send("Action réservée aux administrateurs du serveur.", ephemeral=True)
        if self.sync_lock.locked():
            return await ctx.send("Actualisation en cours.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        async with self.sync_lock:
            try:
                await asyncio.to_thread(pro.prepare)
                count = await pro.refresh_external()
                message = f"LCK et LTA · {count} séries reçues."
            except Exception:
                LOGGER.exception("Import LCK et LTA")
                message = "LCK et LTA · import indisponible, horaires existants conservés."
            try:
                job = await asyncio.to_thread(automation.claim, "schedule", True)
                if job:
                    try:
                        result = await automation.run_job("schedule")
                    except Exception:
                        await asyncio.to_thread(automation.finish, "schedule", job, "Calendrier indisponible")
                        raise
                    await asyncio.to_thread(automation.finish, "schedule", job, None)
                else:
                    result = "déjà actualisé ou en cours"
                message += f"\nLFL, LEC et LCS · {result}."
            except Exception:
                LOGGER.exception("Import des horaires Fantasy")
                message += "\nLFL, LEC et LCS · import indisponible. Consulte `/fantasy_db_status`."
        await ctx.send(message, ephemeral=True)

    @slash_command(name="competition_lol", description="Calendrier e-sport et pronostics")
    async def competition_lol(self, ctx: SlashContext):
        pass

    async def _show(self, ctx, view, league, page, weeks=None, private=False):
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur.", ephemeral=True)
        await ctx.defer(ephemeral=private)
        try:
            body, controls = await asyncio.to_thread(
                render, view, int(ctx.guild_id), int(ctx.author_id), league, page, weeks,
            )
        except Exception:
            LOGGER.exception("Affichage des pronostics")
            body, controls = "Calendrier indisponible. Réessaie dans quelques minutes.", []
        await ctx.send(body, components=controls, ephemeral=private, allowed_mentions=ui.AllowedMentions.none())

    @competition_lol.subcommand("calendrier", sub_cmd_description="Voir les prochains matchs et voter",
                                options=options(True))
    async def calendrier(self, ctx: SlashContext, ligue=None, page=1, semaines=None):
        await self._show(ctx, "cal", ligue, page, semaines)

    @competition_lol.subcommand("pronostic", sub_cmd_description="Pronostiquer en privé", options=options(True))
    async def pronostic(self, ctx: SlashContext, ligue=None, page=1, semaines=None):
        await self._show(ctx, "cal", ligue, page, semaines, private=True)

    @competition_lol.subcommand("mes_votes", sub_cmd_description="Relire mes choix et mes résultats",
                                options=options())
    async def mes_votes(self, ctx: SlashContext, ligue=None, page=1):
        await self._show(ctx, "mine", ligue, page, private=True)

    @competition_lol.subcommand("classement", sub_cmd_description="Classement des pronostics du serveur",
                                options=options())
    async def classement(self, ctx: SlashContext, ligue=None, page=1):
        await self._show(ctx, "rank", ligue, page)

    @ui.component_callback(re.compile(r"^prono_page:(cal|mine|rank):[A-Z-]+:[0-9-]+:\d+$"))
    async def navigate(self, ctx: ui.ComponentContext):
        _, view, league, weeks, page = ctx.custom_id.split(":")
        await self._show(ctx, view, None if league == "-" else league, int(page),
                         None if weeks == "-" else int(weeks), private=True)

    @ui.component_callback(re.compile(r"^prono:[ef]\d+:[12]:[0-9a-f]{8}$"))
    async def cast(self, ctx: ui.ComponentContext):
        if not ctx.guild_id:
            return await ctx.send("Vote depuis ton serveur.", ephemeral=True)
        _, fixture, side, expected = ctx.custom_id.split(":")
        await ctx.defer(ephemeral=True)
        try:
            pick, cutoff = await asyncio.to_thread(
                pro.vote, int(ctx.guild_id), int(ctx.author_id), fixture, int(side), expected,
            )
            message = (f"Vote enregistré pour **{team(pick)}**. Tu peux modifier ton choix avant "
                       f"<t:{int(cutoff.timestamp())}:f> en cliquant sur l’autre équipe.")
        except pro.VoteError as error:
            message = str(error)
        except Exception:
            LOGGER.exception("Enregistrement du pronostic")
            message = "Vote non confirmé. Consulte `/competition_lol mes_votes` avant de réessayer."
        await ctx.send(message, ephemeral=True, allowed_mentions=ui.AllowedMentions.none())


def setup(bot):
    LolPronostic(bot)
