"""Profil privé à partir des comptes actifs du serveur."""
import asyncio
from collections import Counter
from io import BytesIO
import logging
import re

import interactions as it

from fonctions import community as data
from fonctions import rivalry
from fonctions.gestion_bdd import engine
from fonctions.lol_season import season_activity

log = logging.getLogger(__name__)
VIEWS = {"home": "Profil", "lol": "LoL", "tft": "TFT", "fantasy": "Fantasy", "trend": "Progression"}


def player_option(name, required=True):
    return it.SlashCommandOption(name=name, description="Pseudo ou Pseudo#TAG sur ce serveur",
                                 type=it.OptionType.STRING, required=required, autocomplete=True)


async def names(ctx):
    values = []
    if ctx.guild_id:
        values = await asyncio.to_thread(data.suggestions, engine, int(ctx.guild_id), ctx.input_text or "")
    await ctx.send(choices=[dict(name=name, value=name) for name in values])


async def snapshot(ctx, targets, **kwargs):
    if not ctx.guild_id:
        raise data.CommunityError("Utilise cette commande sur un serveur.")
    async with season_activity():
        return await asyncio.to_thread(data.read, engine, int(ctx.guild_id), int(ctx.author.id), targets, **kwargs)


async def error(ctx, exc):
    if isinstance(exc, data.CommunityError):
        message = str(exc)
    else:
        log.exception("Lecture du profil communautaire")
        message = "Données temporairement indisponibles. Réessaie dans quelques minutes."
    await ctx.send(message, ephemeral=True)


def profile(view, info, viewer):
    p = info.players[0]
    embed = it.Embed(title=f"{p.name}  ·  {VIEWS[view]}", color=0x44D9BF)
    if view in ("home", "lol"):
        body = data.lol_summary(p)
        if p.games:
            champs = Counter(g.champion for g in p.games)
            best = " · ".join(f"{c} ×{n}" for c, n in champs.most_common(3))
            body += f"\n{p.best_role}  /  {best}\n7 jours · {data.signed(info.change(p, 7))}"
        embed.add_field(name=f"Solo/Duo S{info.season}  ·  {p.lol_rank}", value=body, inline=False)
        if view == "lol" and p.games:
            embed.add_field(name="Parties récentes  ·  K/D/A", value="\n".join(
                f"{'🟩' if g.victoire else '🟥'} {g.champion} · {g.kills}/{g.deaths}/{g.assists}"
                for g in reversed(p.games[-8:])), inline=False)
    if view in ("home", "tft"):
        body = data.tft_summary(p)
        if view == "tft":
            dated = [str(g.top) for g in p.tft if g.played_at]
            if dated:
                body += "\nPlacements récents, du plus ancien au dernier\n" + " → ".join(dated[-15:])
            body += "\nDétails avec `/tft historique`."
        embed.add_field(name=f"TFT classé · set {info.set_number}  ·  {p.tft_rank}", value=body, inline=False)
    if view in ("home", "fantasy"):
        summaries = [data.fantasy_summary(board, p.owner) for board in info.boards if p.owner in board.users.values()]
        limit = 2 if view == "home" else 15
        for line in summaries[:limit]:
            embed.add_field(name="Fantasy", value=line, inline=False)
        if len(summaries) > limit:
            embed.add_field(name="Autres ligues", value="Voir `/fantasy ligues`.", inline=False)
        if not summaries:
            embed.add_field(name="Fantasy", value="Aucun classement visible sur ce serveur.", inline=False)
    if view == "trend":
        changes = [f"**{d} jours** · {data.signed(info.change(p, d))}" for d in (7, 14, 30)]
        embed.add_field(name=f"Solo/Duo  ·  {p.lol_rank}", value="\n".join(changes), inline=False)
        if p.games:
            embed.add_field(name="Forme sur les 10 dernières parties", value="".join(
                "🟩" if g.victoire else "🟥" for g in p.games[-10:]), inline=False)
        embed.set_footer(text="L’écart nécessite un rang connu avant la période, dans la même saison.")
    buttons = [it.Button(label=label, custom_id=f"profil:{viewer}:{p.id}:{key}", disabled=key == view,
                         style=it.ButtonStyle.PRIMARY if key == view else it.ButtonStyle.SECONDARY)
               for key, label in VIEWS.items()]
    controls = [it.ActionRow(*buttons)]
    if p.games:
        controls.append(it.ActionRow(it.Button(label="Voir le radar LoL", style=it.ButtonStyle.SECONDARY,
                                              custom_id=f"profil:{viewer}:{p.id}:radar")))
    return dict(embeds=embed, components=controls)


def radar(p, guild, season):
    from fonctions.lol_radar import load_radar, render_radar
    name, tag = p.name.split("#", 1)
    result = load_radar(name, tag, guild, season)
    if not result["games"]:
        raise data.CommunityError("Aucune mesure disponible pour ce radar.")
    return render_radar(result, p.name, f"Solo/Duo  ·  Saison {season}")


class Community(it.Extension):
    @it.slash_command(name="rivalite", description="Comparer deux comptes LoL, TFT et Fantasy du serveur",
                      contexts=[it.ContextType.GUILD], options=[player_option("joueur1"), player_option("joueur2")])
    async def rivalry_command(self, ctx, joueur1, joueur2):
        await ctx.defer(ephemeral=True)
        try:
            info = await snapshot(ctx, (joueur1, joueur2))
            embed = rivalry.comparison(info)
            try:
                image = await asyncio.to_thread(rivalry.graph, info)
            except Exception:
                log.exception("Rendu de la courbe des rivaux")
                image = None
            if image:
                embed.set_image(url="attachment://rivalite.png")
                try:
                    return await ctx.send(embeds=embed, ephemeral=True,
                                          file=it.File(BytesIO(image), file_name="rivalite.png"))
                except it.errors.Forbidden:
                    embed = rivalry.comparison(info)
            await ctx.send(embeds=embed, ephemeral=True)
        except Exception as exc:
            await error(ctx, exc)

    @rivalry_command.autocomplete("joueur1")
    @rivalry_command.autocomplete("joueur2")
    async def autocomplete_rivalry(self, ctx):
        await names(ctx)

    @it.slash_command(name="profil", description="Profil privé LoL, TFT et Fantasy du serveur",
                      contexts=[it.ContextType.GUILD], options=[
                          player_option("joueur", False),
                          it.SlashCommandOption(name="membre", type=it.OptionType.USER,
                                                description="Chercher par membre Discord", required=False)])
    async def profile_command(self, ctx, joueur=None, membre=None):
        await ctx.defer(ephemeral=True)
        try:
            if joueur and membre:
                raise data.CommunityError("Choisis un pseudo ou un membre Discord.")
            info = await snapshot(ctx, (joueur,), owner=int(membre.id) if membre else None)
            await ctx.send(**profile("home", info, ctx.author.id), ephemeral=True)
        except Exception as exc:
            await error(ctx, exc)

    @profile_command.autocomplete("joueur")
    async def autocomplete_profile(self, ctx):
        await names(ctx)

    @it.component_callback(re.compile(r"^profil:\d+:\d+:(home|lol|tft|fantasy|trend|radar)$"))
    async def switch(self, ctx):
        _, viewer, key, view = ctx.custom_id.split(":")
        if int(viewer) != int(ctx.author.id):
            return await ctx.send("Ouvre ta propre vue avec `/profil`.", ephemeral=True)
        if view == "radar":
            await ctx.defer(ephemeral=True)
        else:
            await ctx.defer(edit_origin=True)
        try:
            info = await snapshot(ctx, (int(key),))
            if view == "radar":
                image = await asyncio.to_thread(radar, info.players[0], int(ctx.guild_id), info.season)
                return await ctx.send(file=it.File(BytesIO(image), file_name="radar.png"), ephemeral=True)
            await ctx.edit_origin(**profile(view, info, viewer))
        except Exception as exc:
            await error(ctx, exc)


def setup(bot):
    Community(bot)
