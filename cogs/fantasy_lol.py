from __future__ import annotations

import asyncio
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

from fonctions.fantasy import trades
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
    return SlashCommandOption(name="league_id", description="Numéro de la Fantasy",
                              type=OptionType.INTEGER, min_value=1)


def offer_options():
    return [league_option(), SlashCommandOption(
        name="offre", description="Numéro de l’offre dans /fantasy echange liste",
        type=OptionType.INTEGER, min_value=1, autocomplete=True,
    )]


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
            lines.append(f"{mark}`{row.id}` **{row.name[:46]}** · {STATUS_LABELS[row.status]} "
                         f"· {row.managers}/{row.max_managers}")
        lines.append("\n`/fantasy info` pour les détails · `/fantasy join` pour participer."
                     if rows else "Lance la première avec `/fantasy create`.")
        await ctx.send("\n".join(lines), ephemeral=True)

    @fantasy.subcommand("calendrier", sub_cmd_description="Séries LFL, LEC et LCS et heure limite commune",
                        options=[SlashCommandOption(name="semaines", type=OptionType.INTEGER,
                                 description="Décalage en semaines (0 = cette semaine, 1 = la prochaine)",
                                 min_value=0, max_value=52, required=False)])
    async def fantasy_calendar(self, ctx: SlashContext, semaines: int = None):
        await ctx.defer(ephemeral=True)
        try:
            cal = await asyncio.to_thread(get_calendar, semaines)
            await ctx.send(calendar_text(cal), ephemeral=True)
        except Exception as exc:
            return await self._error(ctx, exc)

    async def _lineup(self, ctx, league_id, promote=None):
        await ctx.defer(ephemeral=True)
        try:
            lineup = await asyncio.to_thread(
                get_lineup, guild_id=self._guild_id(ctx), league_id=league_id,
                discord_user_id=int(ctx.author_id), promote=promote,
            )
        except Exception as exc:
            return await self._error(ctx, exc)
        prefix = "✅ Remplacement enregistré.\n" if promote else ""
        await ctx.send(prefix + lineup_text(lineup), ephemeral=True)

    @fantasy.subcommand("roster", sub_cmd_description="Consulte tes titulaires, ton équipe et ton banc",
                        options=[league_option()])
    async def fantasy_roster(self, ctx: SlashContext, league_id: int):
        await self._lineup(ctx, league_id)

    @fantasy.subcommand("remplacer", sub_cmd_description="Titularise un joueur du banc au même poste",
                        options=[league_option(), SlashCommandOption(
                            name="joueur", description="Joueur du banc à titulariser",
                            type=OptionType.STRING, autocomplete=True)])
    async def fantasy_swap(self, ctx: SlashContext, league_id: int, joueur: str):
        await self._lineup(ctx, league_id, joueur)

    @fantasy_swap.autocomplete("joueur")
    async def bench_choices(self, ctx: interactions.AutocompleteContext):
        try:
            lineup = await asyncio.to_thread(
                get_lineup, guild_id=self._guild_id(ctx), league_id=int(ctx.kwargs["league_id"]),
                discord_user_id=int(ctx.author_id),
            )
            choices = [{"name": f"{e.player.handle} · {e.player.role.value} · {e.player.competition.value}",
                        "value": e.player.handle} for e in lineup.entries
                       if e.slot == RosterSlot.BENCH and e.player.player_id not in lineup.unavailable
                       and ctx.input_text.casefold() in e.player.handle.casefold()]
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)

    echange = fantasy.group("echange", "Échanges 1 contre 1 entre managers")

    def _trade_args(self, ctx, league_id):
        return dict(guild_id=self._guild_id(ctx), league_id=int(league_id),
                    discord_user_id=int(ctx.author_id))

    @echange.subcommand("proposer", sub_cmd_description="Propose un joueur ou une équipe contre un autre du même type",
                        options=[league_option(),
                                 SlashCommandOption(name="manager", type=OptionType.USER,
                                                    description="Manager de la même ligue"),
                                 SlashCommandOption(name="donne", type=OptionType.STRING,
                                                    description="Ce que tu proposes", autocomplete=True),
                                 SlashCommandOption(name="recois", type=OptionType.STRING,
                                                    description="Ce que tu souhaites recevoir", autocomplete=True)])
    async def trade_propose(self, ctx: SlashContext, league_id: int, manager: interactions.Member,
                            donne: str, recois: str):
        await ctx.defer(ephemeral=True)
        try:
            offer = await asyncio.to_thread(
                trades.propose, **self._trade_args(ctx, league_id), recipient=int(manager.id),
                offered=donne, requested=recois,
            )
        except Exception as exc:
            return await self._error(ctx, exc)
        details = (f"**Fantasy nº {league_id} · Offre nº {offer.id}**\n"
                   f"<@{ctx.author_id}> donne **{offer.offered}** ↔ <@{manager.id}> donne **{offer.requested}**\n"
                   f"Expire <t:{int(offer.deadline.timestamp())}:R>.")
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

    @trade_propose.autocomplete("donne")
    @trade_propose.autocomplete("recois")
    async def trade_assets(self, ctx: interactions.AutocompleteContext):
        try:
            target = ctx.author_id if str(ctx.focussed_option.name) == "donne" else ctx.kwargs["manager"]
            choices = await asyncio.to_thread(
                trades.asset_choices, **self._trade_args(ctx, ctx.kwargs["league_id"]),
                owner=int(getattr(target, "id", target)), search=ctx.input_text,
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
            await asyncio.to_thread(trades.resolve, **self._trade_args(ctx, league_id),
                                    trade_id=offre, action=action)
        except Exception as exc:
            return await self._error(ctx, exc)
        labels = {"accepted": "acceptée. Vérifie ta composition avec `/fantasy roster`",
                  "declined": "refusée", "cancelled": "annulée"}
        await ctx.send(f"✅ Offre nº {offre} {labels[action]}.", ephemeral=True)

    @echange.subcommand("accepter", sub_cmd_description="Accepte une offre reçue et échange les deux éléments",
                        options=offer_options())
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
            rows = await asyncio.to_thread(trades.list_trades, **self._trade_args(ctx, ctx.kwargs["league_id"]))
            cancel = ctx.command.resolved_name.endswith("annuler")
            choices = [{"name": f"nº {r.id} · {r.offered} ↔ {r.requested}"[:100], "value": r.id}
                       for r in rows if (r.sender == int(ctx.author_id)) == cancel
                       and str(ctx.input_text) in str(r.id)]
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)

    @echange.subcommand("liste", sub_cmd_description="Consulte tes offres privées ou les échanges conclus de la ligue",
                        options=[league_option(), SlashCommandOption(
                            name="historique", type=OptionType.BOOLEAN,
                            description="Afficher les échanges acceptés de tous les managers", required=False),
                            SlashCommandOption(name="page", type=OptionType.INTEGER,
                                               description="Page des offres", min_value=1, required=False)])
    async def trade_list(self, ctx: SlashContext, league_id: int, historique: bool = False, page: int = 1):
        await ctx.defer(ephemeral=True)
        try:
            rows = await asyncio.to_thread(trades.list_trades, **self._trade_args(ctx, league_id),
                                           history=bool(historique), page=page or 1)
        except Exception as exc:
            return await self._error(ctx, exc)
        title = "Échanges conclus" if historique else "Mes offres en attente"
        lines = [f"**{title} · Fantasy nº {league_id} · page {page or 1}**"]
        for r in rows:
            when = r.resolved_at if historique else r.locks_at
            direction = "" if historique else ("Envoyée · " if r.sender == int(ctx.author_id) else "Reçue · ")
            lines.append(f"{direction}**nº {r.id}** · <@{r.sender}> {r.offered[:28]} ↔ "
                         f"<@{r.recipient}> {r.requested[:28]} · <t:{int(when.timestamp())}:R>")
        if not rows:
            lines.append("Aucun échange sur cette page.")
        if not historique:
            lines.append("Chaque manager donne l’élément à côté de son nom. "
                         "Utilise `/fantasy echange` pour accepter, refuser ou annuler.")
        await ctx.send("\n".join(lines), ephemeral=True)

    @fantasy.subcommand("classement", sub_cmd_description="Points de saison et duels par journée",
                        options=[league_option(), SlashCommandOption(
                            name="journee", description="Numéro de journée (dernière par défaut)",
                            type=OptionType.INTEGER, min_value=1, required=False)])
    async def fantasy_ranking(self, ctx: SlashContext, league_id: int, journee: int = None):
        await ctx.defer(ephemeral=True)
        try:
            board = await asyncio.to_thread(
                standings, guild_id=self._guild_id(ctx), league_id=league_id, discord_user_id=int(ctx.author_id),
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
            "Les points des 5 titulaires et de l’équipe sont additionnés. "
            "En mode normalisé, on fait d’abord la moyenne des manches de chaque poste.\n"
            "Joueur · +2 kill, −0,5 mort, +1,5 assistance, +0,01 CS, +2/5/10 triple/quadra/penta, "
            "+2 dès 10 kills ou 10 assistances.\n"
            "Équipe · +2 victoire, +2 baron, +1 dragon, +1 tour, +2 premier sang, +2 victoire en moins de 30 min.\n"
            "`/fantasy calendrier` · `/fantasy roster` · `/fantasy remplacer` · `/fantasy classement`",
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
        ],
    )
    async def fantasy_create(
        self,
        ctx: SlashContext,
        nom: str,
        max_managers: int = 8,
        saison: str = "Saison 2027",
        scoring: str = "classic_sum",
    ):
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
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        await ctx.send(
            f"✅ **{league.name}** créée.\n"
            f"ID : `{league.league_id}`\n"
            f"Saison : **{league.season_name}**\n"
            f"Managers : **1/{league.max_managers}**\n"
            f"Tu es inscrit. Invite les autres avec `/fantasy join league_id:{league.league_id}`.",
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
            )
        ],
    )
    async def fantasy_join(self, ctx: SlashContext, league_id: int):
        await ctx.defer(ephemeral=True)
        try:
            league = await asyncio.to_thread(
                join_league,
                league_id=int(league_id),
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
                get_league,
                league_id=int(league_id), guild_id=self._guild_id(ctx)
            )
        except Exception as exc:
            return await self._error(ctx, exc)

        manager_lines = []
        for manager in league.managers:
            position = (
                f"#{manager.draft_position}" if manager.draft_position is not None else "—"
            )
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
            )
        ],
    )
    async def fantasy_draft_start(self, ctx: SlashContext, league_id: int):
        await ctx.defer(ephemeral=False)
        try:
            board = await asyncio.to_thread(
                start_draft,
                league_id=int(league_id),
                guild_id=self._guild_id(ctx),
                requester_discord_id=int(ctx.author_id),
            )
        except Exception as exc:
            return await self._error(ctx, exc, ephemeral=False)

        ordered = [
            manager
            for manager in board.league.managers
            if manager.draft_position is not None
        ]
        ordered.sort(key=lambda manager: int(manager.draft_position))
        order_text = " → ".join(f"<@{manager.discord_user_id}>" for manager in ordered)
        next_text = (
            f"<@{board.next_manager.discord_user_id}>" if board.next_manager else "—"
        )
        await ctx.send(
            f"🐍 **Draft lancé — {board.league.name}**\n"
            f"Ordre du round 1 : {order_text}\n"
            "Le round 2 utilisera l'ordre inverse, puis ainsi de suite.\n\n"
            f"🎯 Premier pick : {next_text}",
            ephemeral=False,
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
    async def fantasy_draft_pick(
        self, ctx: SlashContext, league_id: int, type: str, nom: str
    ):
        await ctx.defer(ephemeral=False)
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
                league_id=int(league_id), guild_id=self._guild_id(ctx)
            )
        except Exception as exc:
            return await self._error(ctx, exc, ephemeral=False)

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
            ephemeral=False,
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
                league_id=int(league_id), guild_id=self._guild_id(ctx)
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

        managers = [
            manager
            for manager in board.league.managers
            if manager.draft_position is not None
        ]
        managers.sort(key=lambda manager: int(manager.draft_position))
        manager_lines = []
        for manager in managers:
            assets = picks_by_manager.get(manager.manager_id, [])
            asset_text = ", ".join(assets) if assets else "—"
            manager_lines.append(
                f"**#{manager.draft_position}** <@{manager.discord_user_id}> "
                f"({len(assets)}/9) : {asset_text}"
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
        if len(message) > 1950:
            message = message[:1920] + "\n… (board tronqué)"
        await ctx.send(message, ephemeral=True)


    @fantasy_draft_pick.autocomplete("nom")
    async def draft_choices(self, ctx: interactions.AutocompleteContext):
        try:
            choices = await asyncio.to_thread(available_assets, int(ctx.kwargs["league_id"]),
                                              self._guild_id(ctx), ctx.kwargs["type"], ctx.input_text)
        except (KeyError, ValueError, TypeError):
            choices = []
        await ctx.send(choices)


def setup(bot):
    FantasyLoL(bot)
