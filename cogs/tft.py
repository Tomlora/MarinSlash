import asyncio
import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import quote

import aiohttp
import interactions
import pandas as pd
from interactions import SlashCommandOption, Extension, SlashContext, slash_command, listen, Task, IntervalTrigger

from fonctions import tft_accounts
from fonctions.channels_discord import chan_discord
from fonctions.gestion_bdd import engine, lire_bdd_perso
from fonctions.lol_lp import rank_change
from utils.emoji import emote_rank_discord, emote_champ_discord
from utils.lol import dict_rankid
from utils.params import Version, set_tft, api_key_lol


logger = logging.getLogger(__name__)
api_key_tft = os.environ.get('API_tft')

my_region = 'euw1'
region = "europe"


async def riot_get(session, path, *, host=region, key=api_key_tft):
    url = f"https://{host}.api.riotgames.com/{path}"
    for attempt in range(2):
        async with session.get(url, headers={"X-Riot-Token": key}) as response:
            if response.status != 429 or attempt:
                response.raise_for_status()
                return await response.json()
            delay = int(response.headers.get("Retry-After", 1))
        await asyncio.sleep(delay)


async def resolve_tft_puuid(session, player):
    """Réutiliser le PUUID TFT connu ou le résoudre via le Riot ID courant."""
    if player.tft_puuid:
        return player.tft_puuid
    if not api_key_lol or not api_key_tft or not player.lol_puuid:
        raise ValueError("Identifiants Riot incomplets pour la synchronisation TFT.")
    account = await riot_get(session, f"riot/account/v1/accounts/by-puuid/{player.lol_puuid}",
                             key=api_key_lol)
    name = quote(account["gameName"], safe="")
    tag = quote(account["tagLine"], safe="")
    tft_account = await riot_get(session, f"riot/account/v1/accounts/by-riot-id/{name}/{tag}",
                                 key=api_key_tft)
    puuid = tft_account.get("puuid")
    if not isinstance(puuid, str) or not puuid.strip():
        raise ValueError("Riot n’a pas renvoyé de PUUID TFT.")
    return puuid.strip()


async def get_stats_ranked(session, puuid):
    stats = await riot_get(session, f"tft/league/v1/by-puuid/{puuid}", host=my_region)
    return next((entry for entry in stats if entry["queueType"] == "RANKED_TFT"), {})


async def get_matchs_by_puuid(session, puuid, count=20):
    matches = await riot_get(session, f"tft/match/v1/matches/by-puuid/{puuid}/ids?start=0&count={count}")
    if not isinstance(matches, list) or not all(isinstance(mid, str) and mid for mid in matches):
        raise aiohttp.ClientPayloadError("Historique TFT invalide.")
    return matches


async def get_data_trait(session):
    url = 'https://raw.communitydragon.org/pbe/plugins/rcp-be-lol-game-data/global/fr_fr/v1/tfttraits.json'
    async with session.get(url) as response:
        if response.status == 200:
            data = await response.json()
        else:
            data = None

        return data


async def matchtft_by_puuid(idgames, session, puuid, match_id=None):
    if match_id is None:
        matches = await get_matchs_by_puuid(session, puuid)
        if not 0 <= idgames < len(matches):
            return None, None, puuid
        match_id = matches[idgames]
    match = await riot_get(session, f"tft/match/v1/matches/{match_id}")
    if match.get("metadata", {}).get("match_id") != match_id:
        raise aiohttp.ClientPayloadError("Identifiant de partie TFT incohérent.")
    return pd.DataFrame(match), match_id, puuid


async def command_players(ctx, *names):
    if not ctx.guild_id:
        await ctx.send("Utilise cette commande sur un serveur Discord.")
        return
    players = tft_accounts.accounts(engine, ctx.guild_id)
    try:
        return [tft_accounts.find_account(players, name) for name in names]
    except ValueError as error:
        await ctx.send(str(error))


def player_color(player):
    return interactions.Color.from_rgb(player.R, player.G, player.B)


@dataclass
class TftGame:
    match_id: str
    stats: dict
    minutes: int
    traits: pd.DataFrame
    units: pd.DataFrame


async def load_game(player, session, idgames=0, match_id=None):
    detail, match_id, tft_puuid = await matchtft_by_puuid(
        idgames, session, player.tft_puuid, match_id
    )
    if detail is None:
        return None
    info = detail["info"]
    participant = next((p for p in info["participants"] if p.get("puuid") == tft_puuid), None)
    if participant is None:
        raise aiohttp.ClientPayloadError("Joueur absent de la partie TFT.")
    last_round = participant["last_round"]
    stage = 2 + sum(last_round >= start for start in (12, 19, 26, 32, 39))
    offset = {2: 4, 3: 11, 4: 18, 5: 25, 6: 32, 7: 39}[stage]
    stats = dict(
        mode="RANKED" if info["queue_id"] == 1100 else "NORMAL",
        top=participant["placement"], gold=participant["gold_left"],
        level=participant["level"], dmg=participant["total_damage_to_players"],
        last_round=f"{stage}-{last_round - offset}", set=info["tft_set_number"],
    )
    return TftGame(match_id, stats, round(info["game_length"] / 60),
                   pd.DataFrame(participant["traits"]), pd.DataFrame(participant["units"]))


async def recap_embed(player, session, game, profile, *, batch_size=0):
    """Le profil Riot est actuel. Une consultation manuelle n’a pas de delta historique."""
    stats = game.stats
    placement = stats["top"]
    numbers = ("one", "two", "three", "four", "five", "six", "seven", "eight")
    place = f":{numbers[placement - 1]}:" if 1 <= placement <= len(numbers) else str(placement)
    embed = interactions.Embed(
        title=f"** {player.name.upper()} ** vient de finir ** {place}ème ** sur tft "
              f"(R : {stats['last_round']}) ({stats['mode']})",
        color=player_color(player),
    )
    embed.add_field(name="Durée de la game :", value=f"{game.minutes} minutes")
    if profile:
        wins, losses = profile["wins"], profile["losses"]
        wr = round(wins / max(wins + losses, 1) * 100, 1)
        tier, rank, lp = profile["tier"], profile["rank"], profile["leaguePoints"]
        label = f"{emote_rank_discord.get(tier, tier)} {rank} | {lp}LP"
        if batch_size:
            change = rank_change(f"{player.tier} {player.rank}", player.LP,
                                 f"{tier} {rank}", lp, dict_rankid)
            label += f" ({change.daily_label()[0]})"
        else:
            label = "Classement actuel · " + label
        embed.add_field(name=label, value=f"Winrate : **{wr}%**", inline=False)
    else:
        embed.add_field(name="Non classé", value="En placement", inline=False)
    if batch_size > 1:
        embed.description = (
            f"{batch_size} parties récupérées · dernière partie affichée. "
            "La variation de LP couvre la période depuis le dernier relevé."
        )

    data = await get_data_trait(session)
    names = {t["trait_id"]: t["display_name"] for t in (data or [])
             if "trait_id" in t and "display_name" in t}
    if not game.traits.empty:
        for trait in game.traits.sort_values("tier_current", ascending=False).itertuples():
            if len(embed.fields) >= 25:
                break
            name = names.get(trait.name) or re.sub(r"(Set\d+_|TFT\d+_)", "", trait.name)
            embed.add_field(name=name, value=f"{trait.tier_current} / {trait.tier_total} \n"
                                              f"Unités: {trait.num_units}", inline=True)

    prices = {0: 1, 1: 2, 2: 3, 4: 4, 6: 5, 7: 6, 8: 6, 9: 5}
    if not game.units.empty:
        for i, unit in enumerate(game.units.sort_values("tier", ascending=False).itertuples()):
            if len(embed.fields) >= 25:
                break
            name = re.sub(r"tft\d+_", "", unit.character_id, flags=re.IGNORECASE)
            emote = emote_champ_discord.get(name.capitalize().replace(" ", ""), name)
            embed.add_field(name=f"{emote} ({prices.get(unit.rarity, '?')}:moneybag:)",
                            value="⭐" * int(unit.tier) or "—", inline=bool(i))
    if len(embed.fields) < 25:
        embed.add_field(name="Stats :bar_chart: : ",
                        value=f":money_with_wings: : **{stats['gold']}** | Level : **{stats['level']}** "
                              f"| DMG infligés : **{stats['dmg']}**", inline=False)
    embed.set_footer(text=f"Version {Version} by Tomlora - Match {game.match_id}")
    return embed


class tft(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot
        self._update_lock = asyncio.Lock()

    @listen()
    async def on_startup(self):
        await asyncio.to_thread(tft_accounts.ensure_schema, engine)
        self.updatetft.start()
        await self.updatetft()

    @slash_command(name="gametft",
                                    description="Recap tft",
                                    options=[
                                        SlashCommandOption(name="summonername",
                                                    description="Pseudo ou Pseudo#TAG",
                                                    type=interactions.OptionType.STRING,
                                                    required=True),
                                        SlashCommandOption(name="idgames",
                                                    description="numero de la game",
                                                    type=interactions.OptionType.INTEGER,
                                                    required=False,
                                                    min_value=0,
                                                    max_value=19)])
    async def gametft(self,
                      ctx: SlashContext,
                      summonername,
                      idgames: int = 0):

        await ctx.defer(ephemeral=False)
        players = await command_players(ctx, summonername)
        if not players:
            return
        try:
            async with aiohttp.ClientSession() as session:
                player = players[0]
                if not player.tft_puuid:
                    return await ctx.send("La synchronisation du PUUID TFT est en attente.")
                game = await load_game(player, session, idgames)
                if game is None:
                    return await ctx.send("Aucune partie TFT trouvée à cette position.")
                profile = await get_stats_ranked(session, player.tft_puuid)
                embed = await recap_embed(player, session, game, profile)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return await ctx.send("Riot est indisponible. Réessaie dans quelques minutes.")
        await ctx.send(embeds=embed)

    async def update_player(self, player, session):
        tft_puuid = player.tft_puuid
        if not tft_puuid or player.needs_initial_sync:
            if not tft_puuid:
                tft_puuid = await resolve_tft_puuid(session, player)
                # Sauvegarder l'identité avant tout appel à l'historique ou au classement.
                needs_sync = await asyncio.to_thread(
                    tft_accounts.link_account, engine, player.tracker_id, tft_puuid,
                    lol_puuid=player.lol_puuid,
                )
                if not needs_sync:
                    return
            matches = await get_matchs_by_puuid(session, tft_puuid, count=1)
            latest = matches[0] if matches else None
            profile = await get_stats_ranked(session, tft_puuid) if latest else {}
            await asyncio.to_thread(tft_accounts.initialize_tracking, engine, player.tracker_id,
                                    tft_puuid, latest, profile)
            return

        pending = player.pending_recap
        if not pending:
            matches = await get_matchs_by_puuid(session, player.tft_puuid, count=20)
            # Riot renvoie les parties de la plus récente à la plus ancienne.
            if player.last_match in matches:
                matches = matches[:matches.index(player.last_match)]
            if not matches:
                return

        channels = await asyncio.to_thread(chan_discord, player.server_id)
        if not channels.tft:
            return
        if not pending:
            games = [await load_game(player, session, match_id=mid) for mid in reversed(matches)]
            profile = await get_stats_ranked(session, player.tft_puuid)
            embed = await recap_embed(player, session, games[-1], profile, batch_size=len(games))
            pending = dict(
                match_id=games[-1].match_id, embed=embed.to_dict(),
                rank=dict(tier=profile.get("tier", "Non-classe"), rank=profile.get("rank", "0"),
                          lp=profile.get("leaguePoints", 0)),
            )
            if not await asyncio.to_thread(tft_accounts.prepare_recap, engine, player, games, pending):
                return

        # Rejouer le même récap après une panne Discord, même après redémarrage du bot.
        channel = await self.bot.fetch_channel(channels.tft)
        await channel.send(embeds=interactions.Embed.from_dict(pending["embed"]))
        await asyncio.to_thread(tft_accounts.confirm_recap, engine, player, pending)

    @Task.create(IntervalTrigger(minutes=5))
    async def updatetft(self):
        if self._update_lock.locked() or not api_key_tft:
            return
        timeout = aiohttp.ClientTimeout(total=20)
        async with self._update_lock, aiohttp.ClientSession(timeout=timeout) as session:
            players = await asyncio.to_thread(tft_accounts.accounts, engine)
            for player in players:
                if not player.tft_enabled:
                    continue
                try:
                    await self.update_player(player, session)
                except Exception:
                    logger.exception("Échec du suivi TFT du compte %s", player.tracker_id)

    @slash_command(name="tftlist", description="Liste des comptes LoL et TFT suivis sur ce serveur")
    async def tftlist(self, ctx: SlashContext):
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        players = tft_accounts.accounts(engine, ctx.guild_id)
        if not players:
            return await ctx.send("Aucun compte suivi. Utilise `/lol_compte add` pour en ajouter un.")
        title = "Comptes suivis sur LoL et TFT"
        if not players[0].tft_enabled:
            title = "Comptes LoL • Module TFT désactivé sur ce serveur"
        for start in range(0, len(players), 100):
            await ctx.send(embeds=interactions.Embed(
                title=title,
                description=", ".join(p.name for p in players[start:start + 100]),
                color=interactions.Color.random()))

    @slash_command(name="tftstats",
                   description="Statistiques globales d'un joueur TFT",
                   options=[
                       SlashCommandOption(name="summonername",
                                          description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False),
                       SlashCommandOption(name="mode",
                                          description="Mode de jeu",
                                          type=interactions.OptionType.STRING,
                                          required=False,
                                          choices=[
                                              {"name": "Ranked", "value": "RANKED"},
                                              {"name": "Normal", "value": "NORMAL"},
                                              {"name": "Tous", "value": "ALL"}
                                          ])])
    async def tftstats(self, ctx: SlashContext, summonername: str, set : int = set_tft, mode: str = "ALL"):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, summonername)
        if not players:
            return
        player = players[0]
        summonername = player.name
        df_stats = lire_bdd_perso('''
            SELECT top, gold, level, dmg, mode, "set"
            FROM trackertft_stats
            WHERE joueur=:id AND "set"=:set AND (:mode='ALL' OR mode=:mode)
        ''', index_col=None, params={"id": player.tft_id, "set": set, "mode": mode}).T

        if df_stats.empty:
            await ctx.send(f"Aucune statistique trouvée pour **{summonername.upper()}**.")
            return

        # Calculs
        total_games = len(df_stats)
        avg_placement = round(df_stats['top'].mean(), 2)
        top1_count = len(df_stats[df_stats['top'] == 1])
        top4_count = len(df_stats[df_stats['top'] <= 4])
        top1_rate = round((top1_count / total_games) * 100, 1)
        top4_rate = round((top4_count / total_games) * 100, 1)
        avg_gold = round(df_stats['gold'].mean(), 1)
        avg_level = round(df_stats['level'].mean(), 1)
        avg_dmg = round(df_stats['dmg'].mean(), 0)

        # Distribution des placements
        placement_dist = df_stats['top'].value_counts().sort_index()

        color = player_color(player)

        # Création de l'embed
        mode_text = "Toutes parties" if mode == "ALL" else mode
        embed = interactions.Embed(
            title=f"📊 Statistiques TFT - {summonername.upper()}",
            description=f"**{total_games}** parties analysées ({mode_text})",
            color=color
        )

        embed.add_field(
            name="🏆 Placements",
            value=f"**Moyenne** : {avg_placement}\n**Top 1** : {top1_count} ({top1_rate}%)\n**Top 4** : {top4_count} ({top4_rate}%)",
            inline=True
        )

        embed.add_field(
            name="📈 Moyennes",
            value=f"**Or restant** : {avg_gold}\n**Niveau** : {avg_level}\n**Dégâts** : {int(avg_dmg)}",
            inline=True
        )

        # Distribution visuelle des placements
        dist_text = ""
        for i in range(1, 9):
            count = placement_dist.get(i, 0)
            percentage = round((count / total_games) * 100, 1) if total_games > 0 else 0
            bar = "█" * int(percentage / 5) + "░" * (20 - int(percentage / 5))
            dist_text += f"`{i}` {bar} {count} ({percentage}%)\n"

        embed.add_field(
            name="📊 Distribution des placements",
            value=dist_text,
            inline=False
        )

        embed.set_footer(text=f'Version {Version} by Tomlora')
        await ctx.send(embeds=embed)


    @slash_command(name="tftleaderboard",
                   description="Classement des joueurs TFT suivis")
    async def tftleaderboard(self, ctx: SlashContext):
        await ctx.defer(ephemeral=False)

        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        players = tft_accounts.accounts(engine, ctx.guild_id)
        if not players:
            return await ctx.send("Aucun joueur suivi trouvé.")
        players.sort(key=lambda p: (dict_rankid.get(f"{p.tier} {p.rank}", 0), int(p.LP or 0)),
                     reverse=True)
        podium = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for i, player in enumerate(players, 1):
            position = podium.get(i, f"`{i}.`")
            if player.needs_initial_sync:
                label = "Synchronisation en attente" if player.tft_enabled else "Module TFT désactivé"
            elif player.tier == "Non-classe":
                label = "Non classé"
            else:
                emote = emote_rank_discord.get(player.tier, "")
                label = f"{emote} {player.tier} {player.rank} ({player.LP} LP)"
            lines.append(f"{position} **{player.name}** - {label}")
        for start in range(0, len(lines), 25):
            embed = interactions.Embed(title="🏆 Classement TFT",
                                       description="\n".join(lines[start:start + 25]),
                                       color=interactions.Color.from_rgb(255, 215, 0))
            embed.set_footer(text=f'Version {Version} by Tomlora')
            await ctx.send(embeds=embed)

    @slash_command(name="tftcompo",
                   description="Compositions les plus jouées/performantes",
                   options=[
                       SlashCommandOption(name="summonername",
                                          description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False),
                       SlashCommandOption(name="tri",
                                          description="Trier par",
                                          type=interactions.OptionType.STRING,
                                          required=False,
                                          choices=[
                                              {"name": "Plus jouées", "value": "count"},
                                              {"name": "Meilleur placement moyen", "value": "avg_top"}
                                          ])])
    async def tftcompo(self, ctx: SlashContext, summonername: str, set: int = set_tft, tri: str = "count"):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, summonername)
        if not players:
            return
        player = players[0]
        summonername = player.name

        # Récupérer les traits avec les placements
        df_traits = lire_bdd_perso('''
            SELECT t.name, t.tier_current, t.tier_total, t.num_units, t.id, s.top
            FROM trackertft_traits t
            INNER JOIN trackertft_stats s ON t.id = s.match_id AND t.joueur = s.joueur
            WHERE t.joueur=:id AND s."set"=:set
            AND t.tier_current > 0
        ''', index_col=None, params={"id": player.tft_id, "set": set}).T

        if df_traits.empty:
            await ctx.send(f"Aucune composition trouvée pour **{summonername.upper()}**.")
            return

        # Nettoyer les noms de traits
        df_traits['name_clean'] = df_traits['name'].apply(
            lambda x: re.sub(r'(Set\d+_|TFT\d+_)', '', x)
        )

        # Agréger par trait
        trait_stats = df_traits.groupby('name_clean').agg(
            count=('id', 'nunique'),
            avg_top=('top', 'mean'),
            total_units=('num_units', 'sum')
        ).reset_index()

        # Trier
        if tri == "count":
            trait_stats = trait_stats.sort_values('count', ascending=False)
        else:
            trait_stats = trait_stats.sort_values('avg_top', ascending=True)

        # Top 10
        trait_stats = trait_stats.head(10)

        color = player_color(player)

        # Création de l'embed
        tri_text = "les plus jouées" if tri == "count" else "les plus performantes"
        embed = interactions.Embed(
            title=f"🎯 Compositions {tri_text} - {summonername.upper()}",
            color=color
        )

        compo_text = ""
        for idx, row in trait_stats.iterrows():
            name = row['name_clean']
            count = row['count']
            avg_top = round(row['avg_top'], 2)
            compo_text += f"**{name}** : {count} parties | Moy. {avg_top}\n"

        embed.add_field(name="Top 10 Traits", value=compo_text or "Aucune donnée", inline=False)
        embed.set_footer(text=f'Version {Version} by Tomlora')

        await ctx.send(embeds=embed)


    @slash_command(name="tftcompare",
                   description="Comparer deux joueurs TFT",
                   options=[
                       SlashCommandOption(name="joueur1",
                                          description="Premier joueur",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name="joueur2",
                                          description="Deuxième joueur",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False)])
    async def tftcompare(self, ctx: SlashContext, joueur1: str, joueur2: str, set: int = set_tft):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, joueur1, joueur2)
        if not players:
            return
        joueur1, joueur2 = (p.name for p in players)

        def get_player_stats(player):
            df = lire_bdd_perso('''
                SELECT top, gold, level, dmg
                FROM trackertft_stats
                WHERE joueur=:id AND "set"=:set
            ''', index_col=None, params={"id": player.tft_id, "set": set}).T

            if df.empty:
                return None
            
            total = len(df)
            return {
                'games': total,
                'avg_top': round(df['top'].mean(), 2),
                'top1': len(df[df['top'] == 1]),
                'top4': len(df[df['top'] <= 4]),
                'top1_rate': round((len(df[df['top'] == 1]) / total) * 100, 1),
                'top4_rate': round((len(df[df['top'] <= 4]) / total) * 100, 1),
                'avg_gold': round(df['gold'].mean(), 1),
                'avg_level': round(df['level'].mean(), 1),
                'avg_dmg': round(df['dmg'].mean(), 0)
            }

        stats1 = get_player_stats(players[0])
        stats2 = get_player_stats(players[1])

        if not stats1:
            await ctx.send(f"Aucune statistique trouvée pour **{joueur1.upper()}**.")
            return
        if not stats2:
            await ctx.send(f"Aucune statistique trouvée pour **{joueur2.upper()}**.")
            return

        # Fonction pour afficher qui est meilleur
        def compare(val1, val2, lower_is_better=False):
            if lower_is_better:
                if val1 < val2:
                    return "🟢", "🔴"
                elif val1 > val2:
                    return "🔴", "🟢"
            else:
                if val1 > val2:
                    return "🟢", "🔴"
                elif val1 < val2:
                    return "🔴", "🟢"
            return "🟡", "🟡"

        embed = interactions.Embed(
            title=f"⚔️ {joueur1.upper()} vs {joueur2.upper()}",
            color=interactions.Color.from_rgb(138, 43, 226)
        )

        # Comparaisons
        comparisons = [
            ("Parties jouées", stats1['games'], stats2['games'], False),
            ("Placement moyen", stats1['avg_top'], stats2['avg_top'], True),
            ("Top 1 rate", f"{stats1['top1_rate']}%", f"{stats2['top1_rate']}%", False),
            ("Top 4 rate", f"{stats1['top4_rate']}%", f"{stats2['top4_rate']}%", False),
            ("Or moyen", stats1['avg_gold'], stats2['avg_gold'], False),
            ("Niveau moyen", stats1['avg_level'], stats2['avg_level'], False),
            ("Dégâts moyens", int(stats1['avg_dmg']), int(stats2['avg_dmg']), False),
        ]

        j1_text = ""
        j2_text = ""

        for label, v1, v2, lower_better in comparisons:
            # Convertir pour comparaison numérique si pourcentage
            v1_num = float(str(v1).replace('%', '')) if isinstance(v1, str) else v1
            v2_num = float(str(v2).replace('%', '')) if isinstance(v2, str) else v2
            
            e1, e2 = compare(v1_num, v2_num, lower_better)
            j1_text += f"{e1} **{label}** : {v1}\n"
            j2_text += f"{e2} **{label}** : {v2}\n"

        embed.add_field(name=joueur1.upper(), value=j1_text, inline=True)
        embed.add_field(name=joueur2.upper(), value=j2_text, inline=True)

        embed.set_footer(text=f'Version {Version} by Tomlora • 🟢 Meilleur | 🔴 Moins bon | 🟡 Égalité')

        await ctx.send(embeds=embed)


    @slash_command(name="tftunits",
                   description="Champions les plus joués par un joueur",
                   options=[
                       SlashCommandOption(name="summonername",
                                          description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False),
                       SlashCommandOption(name="tri",
                                          description="Trier par",
                                          type=interactions.OptionType.STRING,
                                          required=False,
                                          choices=[
                                              {"name": "Plus joués", "value": "count"},
                                              {"name": "Meilleur placement", "value": "avg_top"}
                                          ])])
    async def tftunits(self, ctx: SlashContext, summonername: str, set: int = set_tft, tri: str = "count"):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, summonername)
        if not players:
            return
        player = players[0]
        summonername = player.name

        # Récupérer les unités avec les placements
        df_units = lire_bdd_perso('''
            SELECT m.character_id, m.tier, m.rarity, m.id, s.top
            FROM trackertft_mobs m
            INNER JOIN trackertft_stats s ON m.id = s.match_id AND m.joueur = s.joueur
            WHERE m.joueur=:id AND s."set"=:set
        ''', index_col=None, params={"id": player.tft_id, "set": set}).T

        if df_units.empty:
            await ctx.send(f"Aucune unité trouvée pour **{summonername.upper()}**.")
            return

        # Nettoyer les noms
        df_units['name_clean'] = df_units['character_id'].apply(
            lambda x: re.sub(r'tft\d+_', '', x, flags=re.IGNORECASE)
        )

        # Agréger par unité
        unit_stats = df_units.groupby('name_clean').agg(
            count=('id', 'nunique'),
            avg_top=('top', 'mean'),
            avg_tier=('tier', 'mean')
        ).reset_index()

        # Trier
        if tri == "count":
            unit_stats = unit_stats.sort_values('count', ascending=False)
        else:
            unit_stats = unit_stats.sort_values('avg_top', ascending=True)

        # Top 15
        unit_stats = unit_stats.head(15)

        color = player_color(player)

        # Création de l'embed
        tri_text = "les plus joués" if tri == "count" else "les plus performants"
        embed = interactions.Embed(
            title=f"👾 Champions {tri_text} - {summonername.upper()}",
            color=color
        )

        units_text = ""
        for idx, row in unit_stats.iterrows():
            name = row['name_clean'].capitalize()
            count = row['count']
            avg_top = round(row['avg_top'], 2)
            avg_tier = round(row['avg_tier'], 1)
            
            # Récupérer l'emote du champion
            emote = emote_champ_discord.get(name.replace(" ", ""), name)
            stars = "⭐" * int(round(avg_tier))
            
            units_text += f"{emote} **{name}** {stars} : {count} parties | Moy. {avg_top}\n"

        embed.add_field(name="Top 15 Champions", value=units_text or "Aucune donnée", inline=False)
        embed.set_footer(text=f'Version {Version} by Tomlora')

        await ctx.send(embeds=embed)


def setup(bot):
    tft(bot)
