"""Vues persistantes Teamfight / Ganks et compatibilité des anciens boutons."""
import asyncio
import logging
import re
from io import BytesIO

import interactions
from interactions import Extension, component_callback

from fonctions.match.match_views import (
    load_analysis, load_progress, build_analysis_pages, build_progress_pages,
    load_teamfights, load_ganks, build_teamfight_pages, build_gank_pages,
)

from fonctions.match.recap_details import load_score, build_score_pages, gold_response, load_encounters
from fonctions.match.player_profiles import load_players, build_player_pages
from fonctions.match.utils import leagueofgraphs_url

log = logging.getLogger(__name__)
OPEN_RE = re.compile(r"^lolview_open_(teamfight|ganks|score|gold|analysis|progress|players|encounters)_([A-Z0-9]+_[0-9]+)_([0-9]+)$")
ENCOUNTER_RE = re.compile(r"^lolview_encounter_([A-Z0-9]+_[0-9]+)_([0-9]+)$")
ENCOUNTER_PAGE_RE = re.compile(
    r"^lolview_page_encounters_([A-Z0-9]+_[0-9]+)_([0-9]+)_([0-8])_([0-9]{1,6})_(?:prev|next)$"
)
GAMES_PER_PAGE = 5
PAGE_RE = re.compile(
    r"^lolview_page_(teamfight|ganks|score|gold|analysis|progress|players)_([A-Z0-9]+_[0-9]+)_([0-9]+)_([0-9]+)_(?:prev|next|go)$"
)
LOAD_TIMEOUT = 8
GOLD_MODE_RE = re.compile(r"^lolgold_(relative|total)_([A-Z0-9]+_[0-9]+)_([0-9]+)$")


def encounter_game_line(game):
    date = int(game["date"])
    result = "Victoire" if game["won"] else "Défaite"
    side = "Ensemble" if game["together"] else "Adversaires"
    line = f"<t:{date}:d> <t:{date}:t> · {result} · {side}"
    match_id = game.get("match_id")
    if not isinstance(match_id, str) or not re.fullmatch(r"EUW1_[0-9]{1,20}", match_id):
        return f"{line} · Lien indisponible"
    index = game.get("id_participant")
    if type(index) is not int or not 0 <= index <= 9:
        index = None
    return f"{line} · [Voir ↗]({leagueofgraphs_url(match_id, index)})"


def encounter_response(data, match_id, joueur, target, page=0):
    """Un joueur à la fois, depuis le point de vue du compte affiché sur le récap."""
    players = data.get("players", [])
    if not players or not 0 <= target < len(players):
        return None

    def result(wins, losses):
        return f"**{wins} V** · **{losses} D**" if wins + losses else "Aucune partie"

    def label(name):
        return " ".join(re.sub(r"[<>*_~|`@]", "", name).split())[:65] or "Joueur"

    player = players[target]
    total = player["total"]
    embed = interactions.Embed(
        title="Rencontres en ranked",
        description=f"**{label(player['name'])}** · {total} rencontre{'s' if total > 1 else ''}\n"
                    f"Résultats de {label(data['tracked'])} avant cette partie",
        color=0x5865F2,
    )
    embed.add_field(name="Ensemble", value=result(player["ally_wins"], player["ally_losses"]), inline=True)
    embed.add_field(name="Adversaires", value=result(player["enemy_wins"], player["enemy_losses"]), inline=True)
    embed.add_field(name="Dernière rencontre", value=f"<t:{player['last_seen']}:D>", inline=False)
    games = player.get("games", [])
    pages = max(1, (len(games) + GAMES_PER_PAGE - 1) // GAMES_PER_PAGE)
    page = max(0, min(page, pages - 1))
    note = "Parties RANKED enregistrées par le bot"
    if games:
        start = page * GAMES_PER_PAGE
        lines = [encounter_game_line(game) for game in games[start:start + GAMES_PER_PAGE]]
        title = "Parties sur LeagueOfGraphs"
        if pages > 1:
            title += f" · {page + 1}/{pages}"
        embed.add_field(name=title, value="\n".join(lines), inline=False)
    else:
        note += " · Liste indisponible pour cet ancien récap"
    if player["by_name"]:
        note += f" · {player['by_name']} par Riot ID complet uniquement"
    embed.set_footer(text=note)
    controls = []
    if len(players) > 1:
        menu = interactions.StringSelectMenu(
            *(interactions.StringSelectOption(label=label(p["name"]), value=str(i), default=i == target)
              for i, p in enumerate(players)),
            placeholder="Choisir un joueur déjà croisé",
            custom_id=f"lolview_encounter_{match_id}_{joueur}",
        )
        controls.append(interactions.ActionRow(menu))
    controls.extend(page_components("encounters", match_id, joueur, page, pages, player=target))
    return embed, controls


def page_components(kind, match_id, joueur, index, total, *, player=None):
    token = f"{kind}_{match_id}_{joueur}"
    close = interactions.Button(
        style=interactions.ButtonStyle.DANGER, label="Fermer", custom_id="lolview_close",
    )
    if kind == "encounters":
        if total == 1:
            return [interactions.ActionRow(close)]
        token += f"_{player}"
    if kind == "players" and total in (2, 3):
        labels = ("Alliés", "Adversaires", "Face-à-face")
        tabs = [interactions.Button(
            style=interactions.ButtonStyle.PRIMARY if i == index else interactions.ButtonStyle.SECONDARY,
            label=label, disabled=i == index, custom_id=f"lolview_page_{token}_{i}_go",
        ) for i, label in enumerate(labels[:total])]
        return [interactions.ActionRow(*tabs, close)]

    return [interactions.ActionRow(
        interactions.Button(
            style=interactions.ButtonStyle.SECONDARY, label="◀ Précédent",
            custom_id=f"lolview_page_{token}_{max(0, index - 1)}_prev", disabled=index == 0,
        ),
        interactions.Button(
            style=interactions.ButtonStyle.PRIMARY, label="Suivant ▶",
            custom_id=f"lolview_page_{token}_{min(total - 1, index + 1)}_next", disabled=index >= total - 1,
        ),
        close,
    )]


def load_pages(kind, match_id, joueur):
    loaders = {
        "players": (load_players, build_player_pages),
        "score": (load_score, build_score_pages),
        "teamfight": (load_teamfights, build_teamfight_pages),
        "ganks": (load_ganks, build_gank_pages),
        "analysis": (load_analysis, build_analysis_pages),
        "progress": (load_progress, build_progress_pages),
    }
    loader, builder = loaders[kind]
    data = loader(match_id, joueur)
    return None if data is None else builder(*data)


class LolMatchViews(Extension):
    def __init__(self, bot):
        self.bot = bot

    async def _show(self, ctx, kind, match_id, joueur, target=0, edit=False, gold_mode="relative",
                    encounter_page=0):
        # L'ACK précède toute requête SQL. Le message public n'est jamais modifié.
        if edit:
            await ctx.defer(edit_origin=True)
        else:
            await ctx.defer(ephemeral=True)

        async def reply(**kwargs):
            if edit:
                if kind == "gold":
                    return await ctx.edit(attachments=[], **kwargs)
                return await ctx.edit_origin(**kwargs)
            return await ctx.send(**kwargs, ephemeral=True)

        try:
            if kind == "encounters":
                data = await asyncio.wait_for(
                    asyncio.to_thread(load_encounters, match_id, int(joueur)), timeout=LOAD_TIMEOUT,
                )
                response = encounter_response(data, match_id, joueur, int(target), encounter_page)
                if response is None:
                    return await reply(content="Ces rencontres ne sont plus disponibles.", embeds=[], components=[])
                embed, controls = response
                return await reply(content="", embeds=embed, components=controls)
            if kind == "gold":
                index = max(0, min(int(target), 2))
                data = await asyncio.wait_for(
                    asyncio.to_thread(gold_response, match_id, int(joueur), index, gold_mode), timeout=LOAD_TIMEOUT,
                )
                if data is None:
                    return await reply(content="Les données sauvegardées de cette partie ne sont plus disponibles.",
                                       embeds=[], components=[])
                embed, png = data
                filename = ("gold_diff.png", "gold_roles.png", "gold_players.png")[index]
                kwargs = {"file": interactions.File(BytesIO(png), file_name=filename)} if png else {}
                controls = page_components(kind, match_id, joueur, index, 3)
                if index == 2:
                    controls.append(interactions.ActionRow(*[
                        interactions.Button(style=interactions.ButtonStyle.PRIMARY if mode == gold_mode else interactions.ButtonStyle.SECONDARY,
                                            label=label, custom_id=f"lolgold_{mode}_{match_id}_{joueur}", disabled=mode == gold_mode)
                        for mode, label in (("relative", "Écart au joueur suivi"), ("total", "Or total"))
                    ]))
                return await reply(content="", embeds=embed,
                                   components=controls, **kwargs)
            pages = await asyncio.wait_for(
                asyncio.to_thread(load_pages, kind, match_id, int(joueur)), timeout=LOAD_TIMEOUT,
            )
            if not pages:
                return await reply(
                    content="Les données sauvegardées de cette partie ne sont plus disponibles.",
                    embeds=[], components=[],
                )
            index = max(0, min(int(target), len(pages) - 1))
            await reply(
                content="", embeds=pages[index],
                components=page_components(kind, match_id, joueur, index, len(pages)),
            )
        except asyncio.TimeoutError:
            await reply(
                content="La lecture prend trop de temps. Rouvre le bouton dans quelques instants.",
                embeds=[], components=[],
            )
        except Exception:
            log.exception("Consultation %s impossible pour %s / %s", kind, match_id, joueur)
            await reply(
                content="Impossible de charger ces données. Réessaie plus tard.",
                embeds=[], components=[],
            )

    @component_callback(OPEN_RE)
    async def on_open(self, ctx):
        match = OPEN_RE.fullmatch(ctx.custom_id)
        if match:
            await self._show(ctx, *match.groups())

    @component_callback(ENCOUNTER_RE)
    async def on_encounter(self, ctx):
        match = ENCOUNTER_RE.fullmatch(ctx.custom_id)
        if match:
            target = ctx.values[0] if ctx.values and re.fullmatch(r"[0-8]", ctx.values[0]) else -1
            await self._show(ctx, "encounters", *match.groups(), target=target, edit=True)

    @component_callback(ENCOUNTER_PAGE_RE)
    async def on_encounter_page(self, ctx):
        match = ENCOUNTER_PAGE_RE.fullmatch(ctx.custom_id)
        if match:
            match_id, joueur, target, page = match.groups()
            await self._show(ctx, "encounters", match_id, joueur, target=target, edit=True, encounter_page=int(page))

    @component_callback(PAGE_RE)
    async def on_page(self, ctx):
        match = PAGE_RE.fullmatch(ctx.custom_id)
        if match:
            await self._show(ctx, *match.groups(), edit=True)

    @component_callback("lolview_close")
    async def on_close(self, ctx):
        await ctx.defer(edit_origin=True)
        await ctx.edit(content="Consultation terminée.", embeds=[], components=[], attachments=[])

    @component_callback(GOLD_MODE_RE)
    async def on_gold_mode(self, ctx):
        match = GOLD_MODE_RE.fullmatch(ctx.custom_id)
        if match:
            mode, match_id, joueur = match.groups()
            await self._show(ctx, "gold", match_id, joueur, target=2, edit=True, gold_mode=mode)


def setup(bot):
    LolMatchViews(bot)
