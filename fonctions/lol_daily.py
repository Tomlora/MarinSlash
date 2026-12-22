"""Détail privé d'un joueur du bilan Solo/Duo de 24 h."""
import asyncio
import logging
from datetime import datetime, timedelta
from itertools import groupby
from statistics import mean

import interactions

from fonctions.match_worker import fetch_rows


MENU_ID = "lol24h:joueur"
log = logging.getLogger(__name__)

GAMES_SQL = """
    SELECT m.victoire, m.champion, m.kills, m.deaths, m.assists, ms.score
    FROM matchs m
    JOIN tracker t ON t.id_compte = m.joueur
    LEFT JOIN match_scoring ms
        ON ms.match_id = m.match_id AND ms.player_index = m.id_participant
    WHERE m.joueur = :joueur AND t.server_id = :server_id
      AND t.activation = true AND t.banned = false
      AND m.mode = 'RANKED' AND m.datetime BETWEEN :debut AND :fin
    ORDER BY m.datetime, m.id
"""


def player_menu(suivi, active, rank_ids):
    """Conserver les repères du bilan dans le message, même après un redémarrage."""
    if not active:
        return None

    def previous_rank(key):
        row = suivi[key]
        rank = f"{row['tier_jour']} {row['rank_jour']}"
        return rank_ids.get(rank, 0), int(row['LP_jour'])

    previous = sorted(suivi, key=previous_rank, reverse=True)
    positions = {key: i for i, key in enumerate(previous, 1)}
    options = []
    for position, (key, row) in enumerate(suivi.items(), 1):
        if key not in active:
            continue
        end, delta = active[key]
        options.append(interactions.StringSelectOption(
            label=f"{row['riot_id']}#{row['riot_tagline']}",
            value=f"{key}|{end.isoformat()}|{positions[key]}|{position}",
            description=(
                f"{row['tier_jour']} {row['rank_jour']} {row['LP_jour']} LP → "
                f"{row['tier']} {row['rank']} {row['LP']} LP · {delta} LP"
            ),
        ))
    return interactions.StringSelectMenu(
        *options, custom_id=MENU_ID, placeholder="Voir les parties d’un joueur",
    )


def _note(score):
    return f"{score:.1f}/10".replace(".", ",") if score is not None else "—"


def _history(games, best, champion_icon):
    """Garder chaque ligne entière et les emojis en dehors du code Discord."""
    field = ""
    for game in games:
        result = "🟩" if game.victoire else "🟥"
        icon = champion_icon(game.champion) or "❔"
        kda = f"{game.kills}/{game.deaths}/{game.assists}"
        line = f"{result} {icon} `{kda}` · **{_note(game.score)}**"
        if best is not None and game.score == best:
            line += " ★"
        if len(field) + 1 + len(line) > 1024:
            yield field
            field = ""
        field = f"{field}\n{line}" if field else line
    yield field


def _details(option, previous, current, games, champion_icon):
    results = [game.victoire for game in games]
    wins = sum(results)
    streak = max((sum(group) for won, group in groupby(results) if won), default=0)
    scores = [g.score for g in games if g.score is not None]
    best = max(scores, default=None)
    embed = interactions.Embed(
        title=f"{option.label} • 24 h",
        description=f"{option.description}\nClassement du serveur · **n° {previous} → n° {current}**",
        color=0x5865F2,
    )
    summary = f"Note moyenne **{_note(mean(scores) if scores else None)}**"
    if streak > 1:
        summary += f" · **{streak}** victoires de suite"
    embed.add_field(
        name=f"{wins} V / {len(games) - wins} D · {round(100 * wins / len(games))} % de victoires",
        value=summary, inline=False,
    )
    if best is not None:
        embed.set_footer(text="★ Meilleure note de la journée")

    heading = "Parties dans l’ordre de jeu · K/D/A · Note"
    for field in _history(games, best, champion_icon):
        if len(embed) + len(heading) + len(field) > 6000:
            yield embed
            embed = interactions.Embed(title=f"{option.label} • Suite", color=0x5865F2)
        embed.add_field(name=heading, value=field, inline=False)
        heading = "Parties (suite)"
    yield embed


async def show_player(ctx, champion_icon):
    await ctx.defer(ephemeral=True)
    menu = ctx.component
    options = menu.options if menu else []
    option = next((o for o in options if ctx.values == [o.value]), None)
    if not option or not ctx.guild_id:
        return await ctx.send("Ce joueur ne figure pas dans ce bilan.", ephemeral=True)

    try:
        key, timestamp, previous, current = option.value.split("|")
        end = datetime.fromisoformat(timestamp)
        games = await asyncio.to_thread(fetch_rows, GAMES_SQL, {
            "joueur": int(key), "server_id": int(ctx.guild_id),
            "debut": end - timedelta(hours=24), "fin": end,
        })
        if not games:
            return await ctx.send("Aucune partie disponible pour ce bilan.", ephemeral=True)
        for embed in _details(option, previous, current, games, champion_icon):
            await ctx.send(embeds=embed, ephemeral=True)
    except Exception:
        log.exception("Lecture du bilan LoL 24 h impossible")
        await ctx.send("Impossible de charger les parties de ce joueur.", ephemeral=True)
