from __future__ import annotations

import asyncio
import re
from io import BytesIO
from secrets import token_urlsafe
from fonctions.fantasy import planning, cards, demo
from collections import defaultdict

import interactions
from interactions import (
    Extension,
    OptionType,
    SlashCommandChoice,
    SlashCommandOption,
    SlashContext,
    slash_command,
)

from fonctions.fantasy import advisor, insights, management, market, panel, trades
from fonctions.fantasy.standings import correct, finalize
from fonctions.fantasy.calendar import get_calendar
from fonctions.fantasy.display import calendar_text, lineup_text, standings_text
from fonctions.fantasy.lineups import get_lineup
from fonctions.fantasy.models import RosterSlot
from fonctions.fantasy.standings import standings
from fonctions.fantasy.service import (
    FantasyServiceError,
    available_assets,
    list_leagues,
    create_league,
    get_draft_board,
    get_league,
    join_league,
    pick_asset,
    start_draft,
)


STATUS_LABELS = {
    "registration": "Inscriptions",
    "draft": "Draft",
    "active": "Active",
    "finished": "Terminée",
    "cancelled": "Annulée",
}


def league_option():
    return SlashCommandOption(
        name="league_id", description="Numéro de la Fantasy", type=OptionType.INTEGER, min_value=1
    )


def offer_options():
    return [
        league_option(),
        SlashCommandOption(
            name="offre",
            description="Numéro de l’offre dans /fantasy echange liste",
            type=OptionType.INTEGER,
            min_value=1,
            autocomplete=True,
        ),
    ]


def option(name, description, kind=OptionType.STRING, *, required=True, choices=None, **extra):
    if choices:
        extra["choices"] = [SlashCommandChoice(name=label, value=value) for value, label in choices.items()]
    return SlashCommandOption(name=name, description=description, type=kind, required=required, **extra)


def trade_options():
    return [
        league_option(),
        option("manager", "Manager de la même ligue", OptionType.USER),
        option("donne", "Ce que tu proposes", autocomplete=True),
        option("recois", "Ce que tu souhaites recevoir", autocomplete=True),
    ]


class FantasyLoL(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot

    @staticmethod
    def _guild_id(ctx: SlashContext) -> int:
        if ctx.guild_id is None:
            raise FantasyServiceError("Les commandes Fantasy doivent être utilisées sur un serveur.")
        return int(ctx.guild_id)

    @staticmethod
    async def _error(ctx: SlashContext, exc: Exception, *, ephemeral: bool = True):
        if isinstance(exc, FantasyServiceError):
            message = str(exc)
        else:
            message = f"Erreur Fantasy inattendue : `{type(exc).__name__}`."
        await ctx.send(f"❌ {message}", ephemeral=ephemeral)

    @slash_command(name="fantasy", description="Fantasy League of Legends")
    async def fantasy(self, ctx: SlashContext):
        pass

    async def _run(self, ctx, fn, **kwargs):
        await ctx.defer(ephemeral=True)
        try:
            result = await asyncio.to_thread(fn, **kwargs)
        except Exception as exc:
            return await self._error(ctx, exc)
        body, components = result if isinstance(result, tuple) else (result, [])
        await ctx.send(body[:1990], components=components, ephemeral=True)

    @fantasy.subcommand(
        "accueil", sub_cmd_description="Ton équipe, ton adversaire et tes alertes", options=[league_option()]
    )
    async def home(self, ctx: SlashContext, league_id: int):
        await self._run(ctx, panel.render, **self._trade_args(ctx, league_id))

    @fantasy.subcommand(
        "marche",
        sub_cmd_description="Parcourir les joueurs et équipes libres",
        options=[
            league_option(),
            option(
                "poste",
                "Rôle ou équipe",
                required=False,
                choices={r.value: r.value for r in RosterSlot if r != RosterSlot.BENCH},
            ),
            option("ligue", "Championnat", required=False, choices={c: c for c in ("LEC", "LCS", "LFL")}),
        ],
    )
    async def market_page(self, ctx: SlashContext, league_id: int, poste="", ligue=""):
        await self._run(
            ctx,
            panel.render,
            **self._trade_args(ctx, league_id),
            view="marche",
            role=poste or "",
            code=ligue or "",
        )

    @interactions.component_callback(re.compile(r"^fy:\d+:\d+:[a-z]+:\d+:[A-Z]*:[A-Z]*:.*$"))
    async def navigate(self, ctx: interactions.ComponentContext):
        _, user, league, action, page, role, code, extra = ctx.custom_id.split(":", 7)
        if int(user) != int(ctx.author_id):
            return await ctx.send("Ouvre ton espace avec `/fantasy accueil`.", ephemeral=True)
        keys = self._trade_args(ctx, league)
        await ctx.defer(edit_origin=True)
        args = dict(view="marche", page=int(page), role=role, code=code)
        prefix = ""
        try:
            if action in ("view", "refresh"):
                args = dict(view=ctx.values[0] if action == "view" else "accueil")
            elif action == "direct":
                args = dict(view="direct")
            elif action == "opponent":
                args = dict(view="opponent", selected=extra)
            elif action == "market":
                args = dict(view="marche")
            elif action in ("prev", "next"):
                args["page"] += 1 if action == "next" else -1
            elif action == "select":
                args["selected"] = ctx.values[0]
            elif action == "release":
                args.update(selected=extra, release=ctx.values[0])
            elif action == "claim":
                recruit, release = extra.split(",")
                prefix = (
                    await asyncio.to_thread(market.claim, **keys, release=release, recruit=recruit) + "\n"
                )
                args = dict(view="accueil")
            body, controls = await asyncio.to_thread(panel.render, **keys, **args)
        except FantasyServiceError as exc:
            body = f"{exc}\nRetourne à `/fantasy accueil` ou `/fantasy marche`."
            controls = [
                interactions.ActionRow(
                    interactions.Button(
                        style=interactions.ButtonStyle.SECONDARY,
                        label="Retour à mon équipe",
                        custom_id=f"fy:{user}:{league}:refresh:1:::",
                    )
                )
            ]
        await ctx.edit_origin(content=(prefix + body)[:1990], components=controls)

    @fantasy.subcommand(
        "recruter",
        sub_cmd_description="Remplacer un membre de ton effectif par un agent libre",
        options=[
            league_option(),
            option("liberer", "Nom à libérer", autocomplete=True),
            option("recrue", "Agent libre", autocomplete=True),
        ],
    )
    async def recruit(self, ctx: SlashContext, league_id: int, liberer: str, recrue: str):
        await self._run(
            ctx, market.claim, **self._trade_args(ctx, league_id), release=liberer, recruit=recrue
        )

    @recruit.autocomplete("liberer")
    @recruit.autocomplete("recrue")
    async def free_choices(self, ctx: interactions.AutocompleteContext):
        try:
            args = self._trade_args(ctx, ctx.kwargs["league_id"])
            if str(ctx.focussed_option.name) == "liberer":
                choices = await asyncio.to_thread(
                    trades.asset_choices, **args, owner=int(ctx.author_id), search=ctx.input_text
                )
            else:
                rows = await asyncio.to_thread(market.market, **args, query=ctx.input_text)
                prefix = ctx.kwargs.get("liberer", "")[:2]
                choices = [
                    {"name": f"{r.name} · {r.role} · {r.code}"[:100], "value": r.token}
                    for r in rows
                    if prefix not in ("e:", "j:") or r.token.startswith(prefix)
                ]
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices[:25])

    @fantasy.subcommand(
        "joueur",
        sub_cmd_description="Fiche, forme récente et comparaison",
        options=[
            option("nom", "Pseudo", autocomplete=True),
            option("comparer", "Second joueur", autocomplete=True, required=False),
        ],
    )
    async def player_card(self, ctx: SlashContext, nom: str, comparer: str = None):
        await self._run(ctx, insights.profiles, names=[nom, comparer] if comparer else [nom])

    @player_card.autocomplete("nom")
    @player_card.autocomplete("comparer")
    async def profile_names(self, ctx: interactions.AutocompleteContext):
        await ctx.send(await asyncio.to_thread(insights.player_search, ctx.input_text))

    @fantasy.subcommand(
        "bilan",
        sub_cmd_description="Direct, assistant, forme, draft, rivalités, simulations et archives",
        options=[
            league_option(),
            option(
                "vue",
                "Analyse",
                choices={
                    key: panel.PAGES[key]
                    for key in (
                        "direct",
                        "assistant",
                        "forme",
                        "draft",
                        "rivalites",
                        "palmares",
                        "duels",
                        "simulation",
                        "equipe",
                        "records",
                        "manches",
                        "archives",
                        "mercato",
                        "managers",
                        "corrections",
                        "notifications",
                        "pronostics",
                    )
                },
            ),
            option("journee", "Dernière par défaut", OptionType.INTEGER, required=False, min_value=1),
            option("page", "Détail, archives, rivalités ou palmarès", OptionType.INTEGER, required=False, min_value=1),
        ],
    )
    async def review(self, ctx: SlashContext, league_id: int, vue: str, journee: int = None, page: int = 1):
        if vue == "direct" and journee is None:
            return await self._run(ctx, panel.render, **self._trade_args(ctx, league_id), view=vue)
        await self._run(
            ctx, insights.report, **self._trade_args(ctx, league_id), view=vue, number=journee, page=page or 1
        )

    @fantasy.subcommand("quitter", sub_cmd_description="Quitter avant le draft", options=[league_option()])
    async def leave(self, ctx: SlashContext, league_id: int):
        await self._run(ctx, management.manage, **self._trade_args(ctx, league_id), action="quitter")

    gestion = fantasy.group("gestion", "Outils du propriétaire")

    @gestion.subcommand(
        "manager",
        sub_cmd_description="Gérer les participants et la propriété",
        options=[
            league_option(),
            option(
                "action",
                "Opération",
                choices={
                    "exclure": "Exclure avant le draft",
                    "reintegrer": "Lever une exclusion",
                    "remplacer": "Confier la place à un autre membre",
                    "transferer": "Transférer la propriété",
                },
            ),
            option("manager", "Manager concerné", OptionType.USER),
            option("successeur", "Nouveau membre si remplacement", OptionType.USER, required=False),
        ],
    )
    async def managers(self, ctx: SlashContext, league_id: int, action: str, manager, successeur=None):
        if successeur and (
            getattr(successeur, "bot", False) or not isinstance(successeur, interactions.Member)
        ):
            return await ctx.send("Choisis un membre du serveur.", ephemeral=True)
        await self._run(
            ctx,
            management.manage,
            **self._trade_args(ctx, league_id),
            action=action,
            target=int(manager.id),
            replacement=int(successeur.id) if successeur else None,
        )

    @gestion.subcommand(
        "salon",
        sub_cmd_description="Publier les annonces ici ou les désactiver",
        options=[league_option(), option("activer", "Utiliser ce salon", OptionType.BOOLEAN)],
    )
    async def channel_config(self, ctx: SlashContext, league_id: int, activer: bool):
        await self._run(
            ctx,
            management.manage,
            **self._trade_args(ctx, league_id),
            action="salon",
            channel=int(ctx.channel_id) if activer else None,
        )

    @gestion.subcommand(
        "draft",
        sub_cmd_description="Pause, reprise ou retour aux inscriptions",
        options=[
            league_option(),
            option(
                "action",
                "Gestion",
                choices={
                    "pause": "Pause",
                    "reprendre": "Reprendre",
                    "annuler": "Annuler et supprimer les choix",
                },
            ),
            option("confirmer", "Obligatoire pour annuler", OptionType.BOOLEAN, required=False),
        ],
    )
    async def draft_control(self, ctx: SlashContext, league_id: int, action: str, confirmer=False):
        if action == "annuler" and not confirmer:
            return await ctx.send(
                "L’annulation efface tous les choix. Utilise `confirmer:True`.", ephemeral=True
            )
        await self._run(ctx, management.manage, **self._trade_args(ctx, league_id), action=action)

    @gestion.subcommand(
        "saison",
        sub_cmd_description="Valider, rouvrir, archiver ou créer un split",
        options=[
            league_option(),
            option(
                "action",
                "Opération",
                choices={
                    "valider": "Valider une journée",
                    "rouvrir": "Rouvrir une journée",
                    "terminer": "Clôturer et archiver la saison",
                    "split": "Nouveau split",
                },
            ),
            option("journee", "Journée concernée", OptionType.INTEGER, min_value=1, required=False),
            option("nom", "Nom du prochain split", required=False),
            option("confirmer", "Obligatoire pour archiver", OptionType.BOOLEAN, required=False),
        ],
    )
    async def season_control(
        self, ctx: SlashContext, league_id: int, action: str, journee=None, nom=None, confirmer=False
    ):
        keys = self._trade_args(ctx, league_id)
        if action == "terminer" and not confirmer:
            return await ctx.send("L’archivage est définitif. Utilise `confirmer:True`.", ephemeral=True)
        if action == "split":
            return await self._run(ctx, management.manage, **keys, action=action, name=nom)
        await self._run(ctx, finalize, **keys, action=action, number=journee)

    @gestion.subcommand(
        "corriger",
        sub_cmd_description="Corriger une statistique dans la ligue",
        options=[
            league_option(),
            option("manche", "Numéro dans /fantasy bilan", OptionType.INTEGER, min_value=1),
            option("nom", "Pseudo ou équipe"),
            option(
                "champ",
                "Statistique",
                choices={
                    "kills": "Kills",
                    "deaths": "Morts",
                    "assists": "Assistances",
                    "cs": "CS",
                    "triple_kills": "Triples",
                    "quadra_kills": "Quadras",
                    "penta_kills": "Pentas",
                    "won": "Victoire",
                    "barons": "Barons",
                    "dragons": "Dragons",
                    "towers": "Tours",
                    "first_blood": "Premier sang",
                    "duration_seconds": "Durée en secondes",
                },
            ),
            option("valeur", "Nouvelle valeur, oui = 1 et non = 0", OptionType.INTEGER, min_value=0),
            option("motif", "Justification conservée dans la ligue", max_length=250),
        ],
    )
    async def correction(
        self, ctx: SlashContext, league_id: int, manche: int, nom: str, champ: str, valeur: int, motif: str
    ):
        await self._run(
            ctx,
            correct,
            **self._trade_args(ctx, league_id),
            game=manche,
            asset=nom,
            field=champ,
            value=valeur,
            reason=motif,
        )

    @fantasy.subcommand("status", sub_cmd_description="Effectifs 2027, prochaines échéances et accès rapide")
    async def fantasy_status(self, ctx: SlashContext):
        await ctx.defer(ephemeral=True)
        try:
            cal = await asyncio.to_thread(get_calendar)
            await ctx.send(calendar_text(cal, compact=True), ephemeral=True)
        except Exception as exc:
            return await self._error(ctx, exc)

    @fantasy.subcommand("ligues", sub_cmd_description="Retrouve les numéros des Fantasy de ce serveur")
    async def fantasy_leagues(self, ctx: SlashContext):
        await ctx.defer(ephemeral=True)
        try:
            rows = await asyncio.to_thread(list_leagues, self._guild_id(ctx), int(ctx.author_id))
        except Exception as exc:
            return await self._error(ctx, exc)
        lines = ["**Fantasy · Tes ligues et les inscriptions ouvertes**"]
        for row in rows:
            mark = "⭐ " if row.mine else ""
            lines.append(
                f"{mark}`{row.id}` **{row.name[:46]}** · {STATUS_LABELS[row.status]} "
                f"· {row.managers}/{row.max_managers}"
            )
        lines.append(
            "\n`/fantasy info` pour les détails · `/fantasy join` pour participer."
            if rows
            else "Lance la première avec `/fantasy create`."
        )
        await ctx.send("\n".join(lines), ephemeral=True)

    @fantasy.subcommand(
        "calendrier",
        sub_cmd_description="Séries LFL, LEC et LCS et heure limite commune",
        options=[
            SlashCommandOption(
                name="semaines",
                type=OptionType.INTEGER,
                description="Décalage en semaines (0 = cette semaine, 1 = la prochaine)",
                min_value=0,
                max_value=52,
                required=False,
            )
        ],
    )
    async def fantasy_calendar(self, ctx: SlashContext, semaines: int = None):
        await ctx.defer(ephemeral=True)
        try:
            cal = await asyncio.to_thread(get_calendar, semaines)
            await ctx.send(calendar_text(cal), ephemeral=True)
        except Exception as exc:
            return await self._error(ctx, exc)

    async def _lineup(self, ctx, league_id, promote=None, target=None):
        await ctx.defer(ephemeral=True)
        try:
            lineup = await asyncio.to_thread(
                get_lineup,
                guild_id=self._guild_id(ctx),
                league_id=league_id,
                discord_user_id=int(ctx.author_id),
                promote=promote,
                target=target,
            )
        except Exception as exc:
            return await self._error(ctx, exc)
        prefix = "✅ Remplacement enregistré.\n" if promote else ""
        body = lineup_text(lineup, target if target != int(ctx.author_id) else None)
        await ctx.send(prefix + body, ephemeral=True)

    @fantasy.subcommand(
        "roster",
        sub_cmd_description="Ton effectif ou celui d’un autre manager",
        options=[league_option(), option("manager", "Autre manager", OptionType.USER, required=False)],
    )
    async def fantasy_roster(self, ctx: SlashContext, league_id: int, manager=None):
        await self._lineup(ctx, league_id, target=int(manager.id) if manager else None)

    @fantasy.subcommand(
        "remplacer",
        sub_cmd_description="Titularise un joueur du banc au même poste",
        options=[
            league_option(),
            SlashCommandOption(
                name="joueur",
                description="Joueur du banc à titulariser",
                type=OptionType.STRING,
                autocomplete=True,
            ),
        ],
    )
    async def fantasy_swap(self, ctx: SlashContext, league_id: int, joueur: str):
        await self._lineup(ctx, league_id, joueur)

    club = fantasy.group("club", "Outils des managers")

    @club.subcommand(
        "plan",
        sub_cmd_description="Préparer la semaine suivante",
        options=[
            league_option(),
            option("joueur", "Joueur du banc", autocomplete=True, required=False),
            option("effacer", "Réinitialiser", OptionType.BOOLEAN, required=False),
        ],
    )
    async def prepare(self, ctx: SlashContext, league_id: int, joueur: str = None, effacer: bool = False):
        await self._run(ctx, planning.plan, **self._trade_args(ctx, league_id), name=joueur, clear=effacer)

    @club.subcommand(
        "favoris",
        sub_cmd_description="Priorités de draft",
        options=[
            league_option(),
            option(
                "action",
                "Opération",
                choices={"liste": "Voir", "ajouter": "Ajouter", "retirer": "Retirer", "vider": "Vider"},
            ),
            option("type", "Type", choices={"player": "Joueur", "team": "Équipe"}, required=False),
            option("nom", "Nom exact", autocomplete=True, required=False),
        ],
    )
    async def favorites(
        self, ctx: SlashContext, league_id: int, action: str, type: str = "player", nom: str = None
    ):
        await self._run(
            ctx,
            planning.preference,
            **self._trade_args(ctx, league_id),
            action=action,
            kind=type or "player",
            name=nom,
        )

    @favorites.autocomplete("nom")
    async def favorite_names(self, ctx: interactions.AutocompleteContext):
        await ctx.send(
            await asyncio.to_thread(insights.player_search, ctx.input_text, ctx.kwargs.get("type") == "team")
        )

    @gestion.subcommand(
        "programmer",
        sub_cmd_description="Fixer la draft",
        options=[
            league_option(),
            option("date", "JJ/MM/AAAA HH:MM (Paris) ou annuler"),
            option("secondes", "Délai", OptionType.INTEGER, min_value=30, max_value=1800, required=False),
        ],
    )
    async def schedule(self, ctx: SlashContext, league_id: int, date: str, secondes: int = 120):
        await self._run(
            ctx,
            planning.schedule,
            **self._trade_args(ctx, league_id),
            date=date,
            seconds=secondes or 120,
            channel=int(ctx.channel_id),
        )

    @gestion.subcommand(
        "ligue",
        sub_cmd_description="Accès ou annulation",
        options=[
            league_option(),
            option(
                "action",
                "Choix",
                choices={
                    "prive": "Générer un code",
                    "public": "Accès public",
                    "supprimer": "Annuler la ligue",
                },
            ),
            option("confirmer", "Pour annuler", OptionType.BOOLEAN, required=False),
        ],
    )
    async def access(self, ctx: SlashContext, league_id: int, action: str, confirmer: bool = False):
        if action == "supprimer" and not confirmer:
            return await ctx.send(
                "L’annulation ferme la ligue définitivement. Confirme pour continuer.", ephemeral=True
            )
        await self._run(ctx, management.manage, **self._trade_args(ctx, league_id), action=action)

    @club.subcommand(
        "carte",
        sub_cmd_description="Carte à partager",
        options=[
            league_option(),
            option("vue", "Carte", choices={"equipe": "Mon équipe", "resultats": "Résultats"}),
            option("journee", "Journée jouée", OptionType.INTEGER, required=False, min_value=1),
        ],
    )
    async def card(self, ctx: SlashContext, league_id: int, vue: str, journee: int = None):
        await ctx.defer(ephemeral=True)
        try:
            keys = self._trade_args(ctx, league_id)
            board = await asyncio.to_thread(standings, **keys)
            if vue == "resultats":
                names = cards.names_for(self.bot, ctx.guild_id, board)
                data = await asyncio.to_thread(cards.results, board, journee or len(board.rounds), names)
            else:
                if journee:
                    if not 1 <= journee <= len(board.rounds):
                        raise FantasyServiceError("Journée introuvable.")
                    mid = next((m for m, u in board.users.items() if u == int(ctx.author_id)), None)
                    assets = board.rounds[journee - 1][0].data.get(str(mid))
                    if not assets:
                        raise FantasyServiceError("Aucune composition disponible.")
                else:
                    assets = cards.lineup_assets(await asyncio.to_thread(get_lineup, **keys))
                data = await asyncio.to_thread(
                    cards.composition,
                    board.name,
                    ctx.author.display_name,
                    assets,
                    f"JOURNÉE {journee}" if journee else "COMPOSITION",
                )
            await ctx.send(
                file=interactions.File(BytesIO(data), file_name=f"fantasy-{vue}.png"), ephemeral=True
            )
        except Exception as exc:
            await self._error(ctx, exc)

    @club.subcommand(
        "demo",
        sub_cmd_description="Simuler une saison fictive",
        options=[
            option("managers", "Participants", OptionType.INTEGER, min_value=2, max_value=8, required=False),
            option("journees", "Journées", OptionType.INTEGER, min_value=1, max_value=52, required=False),
        ],
    )
    async def simulation(self, ctx: SlashContext, managers: int = 4, journees: int = 6):
        await ctx.defer(ephemeral=True)
        board, names, body = await asyncio.to_thread(demo.simulate, managers or 4, journees or 6)
        image = await asyncio.to_thread(cards.results, board, len(board.rounds), names)
        team = await asyncio.to_thread(
            cards.composition, board.name, names[1], board.rounds[-1][0].data["1"], "DÉMO"
        )
        await ctx.send(
            body,
            files=[
                interactions.File(BytesIO(image), file_name="duels.png"),
                interactions.File(BytesIO(team), file_name="equipe.png"),
            ],
            ephemeral=True,
        )

    @prepare.autocomplete("joueur")
    @fantasy_swap.autocomplete("joueur")
    async def bench_choices(self, ctx: interactions.AutocompleteContext):
        try:
            lineup = await asyncio.to_thread(
                get_lineup,
                guild_id=self._guild_id(ctx),
                league_id=int(ctx.kwargs["league_id"]),
                discord_user_id=int(ctx.author_id),
            )
            choices = [
                {
                    "name": f"{e.player.handle} · {e.player.role.value} · {e.player.competition.value}",
                    "value": e.player.handle,
                }
                for e in lineup.entries
                if e.slot == RosterSlot.BENCH
                and e.player.player_id not in lineup.unavailable
                and ctx.input_text.casefold() in e.player.handle.casefold()
            ]
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)

    echange = fantasy.group("echange", "Échanges 1 contre 1 entre managers")

    def _trade_args(self, ctx, league_id):
        return dict(
            guild_id=self._guild_id(ctx), league_id=int(league_id), discord_user_id=int(ctx.author_id)
        )

    @echange.subcommand(
        "simuler",
        sub_cmd_description="Estimer en privé l’effet d’un échange sur les deux équipes sans envoyer d’offre",
        options=trade_options(),
    )
    async def trade_simulate(
        self, ctx: SlashContext, league_id: int, manager: interactions.Member, donne: str, recois: str
    ):
        await self._run(
            ctx, advisor.simulate, **self._trade_args(ctx, league_id),
            recipient=int(manager.id), offered=donne, requested=recois,
        )

    @echange.subcommand(
        "proposer",
        sub_cmd_description="Propose un joueur ou une équipe contre un autre du même type",
        options=trade_options(),
    )
    async def trade_propose(
        self, ctx: SlashContext, league_id: int, manager: interactions.Member, donne: str, recois: str
    ):
        await ctx.defer(ephemeral=True)
        try:
            offer = await asyncio.to_thread(
                trades.propose,
                **self._trade_args(ctx, league_id),
                recipient=int(manager.id),
                offered=donne,
                requested=recois,
            )
        except Exception as exc:
            return await self._error(ctx, exc)
        details = (
            f"**Fantasy nº {league_id} · Offre nº {offer.id}**\n"
            f"<@{ctx.author_id}> donne **{offer.offered}** ↔ <@{manager.id}> donne **{offer.requested}**\n"
            f"Expire <t:{int(offer.deadline.timestamp())}:R>."
        )
        try:
            await manager.send(
                f"{details}\nSur le serveur d’origine, utilise `/fantasy echange accepter "
                f"league_id:{league_id} offre:{offer.id}` ou `/fantasy echange refuser`.",
                allowed_mentions=interactions.AllowedMentions.none(),
            )
            notice = "Le manager a été prévenu en privé."
        except interactions.errors.HTTPException:
            notice = "Message privé impossible. L’offre reste accessible dans `/fantasy echange liste`."
        await ctx.send(f"✅ {details}\n{notice}", ephemeral=True)

    @trade_simulate.autocomplete("donne")
    @trade_simulate.autocomplete("recois")
    @trade_propose.autocomplete("donne")
    @trade_propose.autocomplete("recois")
    async def trade_assets(self, ctx: interactions.AutocompleteContext):
        try:
            target = ctx.author_id if str(ctx.focussed_option.name) == "donne" else ctx.kwargs["manager"]
            choices = await asyncio.to_thread(
                trades.asset_choices,
                **self._trade_args(ctx, ctx.kwargs["league_id"]),
                owner=int(getattr(target, "id", target)),
                search=ctx.input_text,
            )
            if str(ctx.focussed_option.name) == "recois":
                prefix = str(ctx.kwargs.get("donne", ""))[:2]
                if prefix in {"j:", "e:"}:
                    choices = [c for c in choices if c["value"].startswith(prefix)]
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)

    async def _resolve_trade(self, ctx, league_id, offre, action):
        await ctx.defer(ephemeral=True)
        try:
            await asyncio.to_thread(
                trades.resolve, **self._trade_args(ctx, league_id), trade_id=offre, action=action
            )
        except Exception as exc:
            return await self._error(ctx, exc)
        labels = {
            "accepted": "acceptée. Vérifie ta composition avec `/fantasy roster`",
            "declined": "refusée",
            "cancelled": "annulée",
        }
        await ctx.send(f"✅ Offre nº {offre} {labels[action]}.", ephemeral=True)

    @echange.subcommand(
        "accepter",
        sub_cmd_description="Accepte une offre reçue et échange les deux éléments",
        options=offer_options(),
    )
    async def trade_accept(self, ctx: SlashContext, league_id: int, offre: int):
        await self._resolve_trade(ctx, league_id, offre, "accepted")

    @echange.subcommand("refuser", sub_cmd_description="Refuse une offre reçue", options=offer_options())
    async def trade_decline(self, ctx: SlashContext, league_id: int, offre: int):
        await self._resolve_trade(ctx, league_id, offre, "declined")

    @echange.subcommand("annuler", sub_cmd_description="Retire une offre envoyée", options=offer_options())
    async def trade_cancel(self, ctx: SlashContext, league_id: int, offre: int):
        await self._resolve_trade(ctx, league_id, offre, "cancelled")

    @trade_accept.autocomplete("offre")
    @trade_decline.autocomplete("offre")
    @trade_cancel.autocomplete("offre")
    async def trade_numbers(self, ctx: interactions.AutocompleteContext):
        try:
            rows = await asyncio.to_thread(
                trades.list_trades, **self._trade_args(ctx, ctx.kwargs["league_id"])
            )
            cancel = ctx.command.resolved_name.endswith("annuler")
            choices = [
                {"name": f"nº {r.id} · {r.offered} ↔ {r.requested}"[:100], "value": r.id}
                for r in rows
                if (r.sender == int(ctx.author_id)) == cancel and str(ctx.input_text) in str(r.id)
            ]
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)

    @echange.subcommand(
        "liste",
        sub_cmd_description="Consulte tes offres privées ou les échanges conclus de la ligue",
        options=[
            league_option(),
            SlashCommandOption(
                name="historique",
                type=OptionType.BOOLEAN,
                description="Afficher les échanges acceptés de tous les managers",
                required=False,
            ),
            SlashCommandOption(
                name="page",
                type=OptionType.INTEGER,
                description="Page des offres",
                min_value=1,
                required=False,
            ),
        ],
    )
    async def trade_list(self, ctx: SlashContext, league_id: int, historique: bool = False, page: int = 1):
        await ctx.defer(ephemeral=True)
        try:
            rows = await asyncio.to_thread(
                trades.list_trades,
                **self._trade_args(ctx, league_id),
                history=bool(historique),
                page=page or 1,
            )
        except Exception as exc:
            return await self._error(ctx, exc)
        title = "Échanges conclus" if historique else "Mes offres en attente"
        lines = [f"**{title} · Fantasy nº {league_id} · page {page or 1}**"]
        for r in rows:
            when = r.resolved_at if historique else r.locks_at
            direction = "" if historique else ("Envoyée · " if r.sender == int(ctx.author_id) else "Reçue · ")
            lines.append(
                f"{direction}**nº {r.id}** · <@{r.sender}> {r.offered[:28]} ↔ "
                f"<@{r.recipient}> {r.requested[:28]} · <t:{int(when.timestamp())}:R>"
            )
        if not rows:
            lines.append("Aucun échange sur cette page.")
        if not historique:
            lines.append(
                "Chaque manager donne l’élément à côté de son nom. "
                "Utilise `/fantasy echange` pour accepter, refuser ou annuler."
            )
        await ctx.send("\n".join(lines), ephemeral=True)

    @fantasy.subcommand(
        "classement",
        sub_cmd_description="Points de saison et duels par journée",
        options=[
            league_option(),
            SlashCommandOption(
                name="journee",
                description="Numéro de journée (dernière par défaut)",
                type=OptionType.INTEGER,
                min_value=1,
                required=False,
            ),
        ],
    )
    async def fantasy_ranking(self, ctx: SlashContext, league_id: int, journee: int = None):
        await ctx.defer(ephemeral=True)
        try:
            board = await asyncio.to_thread(
                standings,
                guild_id=self._guild_id(ctx),
                league_id=league_id,
                discord_user_id=int(ctx.author_id),
            )
            await ctx.send(standings_text(board, journee), ephemeral=True)
        except Exception as exc:
            return await self._error(ctx, exc)

    @fantasy.subcommand("rules", sub_cmd_description="Affiche les règles de roster")
    async def fantasy_rules(self, ctx: SlashContext):
        await ctx.send(
            "**Roster Fantasy LoL**\n"
            "• 5 titulaires : TOP / JUNGLE / MID / ADC / SUPPORT\n"
            "• 1 équipe professionnelle\n"
            "• 3 remplaçants\n"
            "• au moins 2 championnats représentés parmi les 5 titulaires\n"
            "• LEC, LCS et LFL\n"
            "• 2 à 8 managers · 9 tours de draft en serpent\n\n"
            "**Une seule échéance pour les trois ligues**\n"
            "Du lundi 9 h au lundi suivant (Paris), le premier match fige toute la composition. "
            "Un report ne rouvre jamais la semaine. Un draft terminé après la limite compte dès la suivante.\n"
            "Avant la limite, échange un joueur contre un joueur ou une équipe contre une équipe. "
            "Les deux managers doivent être d’accord. Voir `/fantasy echange liste`.\n"
            "Sur `/fantasy marche`, le premier recrutement valide l’emporte. Le choix libéré devient disponible.\n"
            "Chaque tour de draft dure 120 secondes par défaut, puis le bot choisit automatiquement.\n"
            "Les points des 5 titulaires et de l’équipe sont additionnés. "
            "En mode normalisé, on fait d’abord la moyenne des manches de chaque poste.\n"
            "Joueur · +2 kill, −0,5 mort, +1,5 assistance, +0,01 CS, +2/5/10 triple/quadra/penta, "
            "+2 dès 10 kills ou 10 assistances.\n"
            "Équipe · +2 victoire, +2 baron, +1 dragon, +1 tour, +2 premier sang, +2 victoire en moins de 30 min.\n"
            "**Titre de la saison**\n"
            "Victoire 3, nul 1, défaite 0. Classement par duel joué, hors exemptions. Départage par "
            "écart moyen puis points moyens. Si l’égalité persiste, le titre est partagé.\n"
            "`/fantasy accueil` · `/fantasy calendrier` · `/fantasy classement` · `/fantasy bilan`",
            ephemeral=True,
        )

    @fantasy.subcommand(
        "create",
        sub_cmd_description="Crée une nouvelle Fantasy et t'y inscrit",
        options=[
            SlashCommandOption(
                name="nom",
                description="Nom de la Fantasy",
                type=OptionType.STRING,
                required=True,
            ),
            SlashCommandOption(
                name="max_managers",
                description="Nombre maximum de managers (2 à 8)",
                type=OptionType.INTEGER,
                required=False,
                min_value=2,
                max_value=8,
            ),
            SlashCommandOption(
                name="saison",
                description="Nom de la saison",
                type=OptionType.STRING,
                required=False,
            ),
            SlashCommandOption(
                name="scoring",
                description="Mode d'agrégation des scores",
                type=OptionType.STRING,
                required=False,
                choices=[
                    SlashCommandChoice(name="Classique", value="classic_sum"),
                    SlashCommandChoice(name="Normalisé", value="normalized"),
                ],
            ),
            option("prive", "Accès par code", OptionType.BOOLEAN, required=False),
        ],
    )
    async def fantasy_create(
        self,
        ctx: SlashContext,
        nom: str,
        max_managers: int = 8,
        saison: str = "Saison 2027",
        scoring: str = "classic_sum",
        prive: bool = False,
    ):
        code = token_urlsafe(12) if prive else None
        await ctx.defer(ephemeral=True)
        try:
            league = await asyncio.to_thread(
                create_league,
                guild_id=self._guild_id(ctx),
                owner_discord_id=int(ctx.author_id),
                name=nom,
                season_name=saison or "Saison 2027",
                max_managers=max_managers or 8,
                scoring_mode=scoring or "classic_sum",
                invite=code,
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        await ctx.send(
            f"✅ **{league.name}** créée.\n"
            f"ID : `{league.league_id}`\n"
            f"Saison : **{league.season_name}**\n"
            f"Managers : **1/{league.max_managers}**\n"
            f"Tu es inscrit. Invite les autres avec `/fantasy join league_id:{league.league_id}`."
            + (
                f"\nCode privé à transmettre · `{code}`\nChoisis un salon privé avec /fantasy gestion salon pour les annonces."
                if code
                else ""
            ),
            ephemeral=True,
        )

    @fantasy.subcommand(
        "join",
        sub_cmd_description="Rejoint une Fantasy en phase d'inscription",
        options=[
            SlashCommandOption(
                name="league_id",
                description="ID de la Fantasy",
                type=OptionType.INTEGER,
                required=True,
                min_value=1,
            ),
            option("code", "Code d’invitation", required=False),
        ],
    )
    async def fantasy_join(self, ctx: SlashContext, league_id: int, code: str = None):
        await ctx.defer(ephemeral=True)
        try:
            league = await asyncio.to_thread(
                join_league,
                league_id=int(league_id),
                code=code,
                guild_id=self._guild_id(ctx),
                discord_user_id=int(ctx.author_id),
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        await ctx.send(
            f"✅ Tu as rejoint **{league.name}** (`{league.league_id}`).\n"
            f"Managers : **{len(league.managers)}/{league.max_managers}**",
            ephemeral=True,
        )

    @fantasy.subcommand(
        "info",
        sub_cmd_description="Affiche une Fantasy et ses managers",
        options=[
            SlashCommandOption(
                name="league_id",
                description="ID de la Fantasy",
                type=OptionType.INTEGER,
                required=True,
                min_value=1,
            )
        ],
    )
    async def fantasy_info(self, ctx: SlashContext, league_id: int):
        await ctx.defer(ephemeral=True)
        try:
            league = await asyncio.to_thread(
                get_league, league_id=int(league_id), guild_id=self._guild_id(ctx), viewer=int(ctx.author_id)
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        manager_lines = []
        for manager in league.managers:
            position = f"#{manager.draft_position}" if manager.draft_position is not None else "—"
            manager_lines.append(f"{position} <@{manager.discord_user_id}>")

        await ctx.send(
            f"🏆 **{league.name}** — `{league.league_id}`\n"
            f"Saison : **{league.season_name}**\n"
            f"État : **{STATUS_LABELS.get(league.status, league.status)}**\n"
            f"Scoring : `{league.scoring_mode}`\n"
            f"Managers : **{len(league.managers)}/{league.max_managers}**\n\n"
            + ("\n".join(manager_lines) if manager_lines else "Aucun manager."),
            ephemeral=True,
        )

    @fantasy.subcommand(
        "draft_start",
        sub_cmd_description="Ferme les inscriptions et lance le snake draft",
        options=[
            SlashCommandOption(
                name="league_id",
                description="ID de la Fantasy",
                type=OptionType.INTEGER,
                required=True,
                min_value=1,
            ),
            option(
                "secondes",
                "Durée par choix, 120 s par défaut",
                OptionType.INTEGER,
                min_value=30,
                max_value=1800,
                required=False,
            ),
        ],
    )
    async def fantasy_draft_start(self, ctx: SlashContext, league_id: int, secondes: int = 120):
        await ctx.defer(ephemeral=True)
        try:
            board = await asyncio.to_thread(
                start_draft,
                league_id=int(league_id),
                guild_id=self._guild_id(ctx),
                requester_discord_id=int(ctx.author_id),
                seconds=secondes or 120,
                channel_id=int(ctx.channel_id),
            )
        except Exception as exc:
            return await self._error(ctx, exc, ephemeral=True)

        ordered = [manager for manager in board.league.managers if manager.draft_position is not None]
        ordered.sort(key=lambda manager: int(manager.draft_position))
        order_text = " → ".join(f"<@{manager.discord_user_id}>" for manager in ordered)
        next_text = f"<@{board.next_manager.discord_user_id}>" if board.next_manager else "—"
        await ctx.send(
            f"🐍 **Draft lancé — {board.league.name}**\n"
            f"Ordre du round 1 : {order_text}\n"
            "Le round 2 utilisera l'ordre inverse, puis ainsi de suite.\n\n"
            f"🎯 Premier choix · {next_text} · sélection automatique après {secondes or 120} s",
            allowed_mentions=interactions.AllowedMentions.none(),
            ephemeral=True,
        )

    @fantasy.subcommand(
        "draft_pick",
        sub_cmd_description="Sélectionne un joueur ou une équipe pendant le draft",
        options=[
            SlashCommandOption(
                name="league_id",
                description="ID de la Fantasy",
                type=OptionType.INTEGER,
                required=True,
                min_value=1,
            ),
            SlashCommandOption(
                name="type",
                description="Joueur ou équipe professionnelle",
                type=OptionType.STRING,
                required=True,
                choices=[
                    SlashCommandChoice(name="Joueur", value="player"),
                    SlashCommandChoice(name="Équipe", value="team"),
                ],
            ),
            SlashCommandOption(
                name="nom",
                description="Recherche par nom, championnat ou poste",
                autocomplete=True,
                type=OptionType.STRING,
                required=True,
            ),
        ],
    )
    async def fantasy_draft_pick(self, ctx: SlashContext, league_id: int, type: str, nom: str):
        await ctx.defer(ephemeral=True)
        try:
            result = await asyncio.to_thread(
                pick_asset,
                league_id=int(league_id),
                guild_id=self._guild_id(ctx),
                discord_user_id=int(ctx.author_id),
                asset_type=type,
                asset_name=nom,
            )
            board = await asyncio.to_thread(
                get_draft_board,
                league_id=int(league_id),
                guild_id=self._guild_id(ctx),
                viewer=int(ctx.author_id),
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        asset_icon = "👤" if result.pick.asset_type == "player" else "🛡️"
        if result.draft_completed:
            next_line = "\n🏁 **Draft terminé !** Retrouve ta composition dans `/fantasy roster`."
        elif board.next_manager is not None:
            next_line = f"\n➡️ Prochain pick : <@{board.next_manager.discord_user_id}>"
        else:
            next_line = ""

        await ctx.send(
            f"✅ Pick **#{result.pick.overall_pick}** — round **{result.pick.round_number}**\n"
            f"{asset_icon} <@{result.pick.discord_user_id}> sélectionne "
            f"**{result.pick.asset_name}**.{next_line}",
            ephemeral=True,
        )

    @fantasy.subcommand(
        "draft_board",
        sub_cmd_description="Affiche l'état du draft et les picks effectués",
        options=[
            SlashCommandOption(
                name="league_id",
                description="ID de la Fantasy",
                type=OptionType.INTEGER,
                required=True,
                min_value=1,
            )
        ],
    )
    async def fantasy_draft_board(self, ctx: SlashContext, league_id: int):
        await ctx.defer(ephemeral=True)
        try:
            board = await asyncio.to_thread(
                get_draft_board,
                league_id=int(league_id),
                guild_id=self._guild_id(ctx),
                viewer=int(ctx.author_id),
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        if board.draft_id is None:
            return await ctx.send(
                f"Le draft de **{board.league.name}** n'a pas encore commencé.",
                ephemeral=True,
            )

        picks_by_manager = defaultdict(list)
        for pick in board.picks:
            icon = "👤" if pick.asset_type == "player" else "🛡️"
            picks_by_manager[pick.manager_id].append(f"{icon}{pick.asset_name[:24]}")

        managers = [manager for manager in board.league.managers if manager.draft_position is not None]
        managers.sort(key=lambda manager: int(manager.draft_position))
        manager_lines = []
        for manager in managers:
            assets = picks_by_manager.get(manager.manager_id, [])
            asset_text = ", ".join(assets) if assets else "—"
            manager_lines.append(
                f"**#{manager.draft_position}** <@{manager.discord_user_id}> ({len(assets)}/9) : {asset_text}"
            )

        next_line = (
            f"\n\n➡️ Au tour de <@{board.next_manager.discord_user_id}>"
            if board.next_manager is not None
            else ""
        )
        message = (
            f"🐍 **{board.league.name} — Draft**\n"
            f"Picks : **{board.completed_picks}/{board.total_picks}**\n\n"
            + "\n".join(manager_lines)
            + next_line
        )
        if board.paused:
            message += "\n⏸️ Draft en pause"
        elif board.deadline:
            message += f"\nChoix automatique <t:{int(board.deadline.timestamp())}:R>"
        if len(message) > 1950:
            message = message[:1920] + "\n… (board tronqué)"
        await ctx.send(message, ephemeral=True)

    @fantasy_draft_pick.autocomplete("nom")
    async def draft_choices(self, ctx: interactions.AutocompleteContext):
        try:
            choices = await asyncio.to_thread(
                available_assets,
                int(ctx.kwargs["league_id"]),
                self._guild_id(ctx),
                ctx.kwargs["type"],
                ctx.input_text,
                viewer=int(ctx.author_id),
            )
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)


def setup(bot):
    FantasyLoL(bot)
