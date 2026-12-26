import asyncio
import logging
import os
import re
from urllib.parse import quote

import aiohttp
import interactions
import pandas as pd
from interactions import SlashCommandOption, Extension, SlashContext, slash_command, listen, Task, IntervalTrigger

from fonctions import tft_accounts
from fonctions.channels_discord import chan_discord
from fonctions.gestion_bdd import engine, sauvegarde_bdd, lire_bdd_perso, requete_perso_bdd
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
    # Les clés LoL et TFT peuvent appartenir à deux applications Riot distinctes.
    if api_key_lol == api_key_tft:
        return player.lol_puuid
    account = await riot_get(session, f"riot/account/v1/accounts/by-puuid/{player.lol_puuid}",
                             key=api_key_lol)
    name = quote(account["gameName"], safe="")
    tag = quote(account["tagLine"], safe="")
    tft_account = await riot_get(session, f"riot/account/v1/accounts/by-riot-id/{name}/{tag}")
    return tft_account["puuid"]


async def get_stats_ranked(session, puuid):
    stats = await riot_get(session, f"tft/league/v1/by-puuid/{puuid}", host=my_region)
    return next((entry for entry in stats if entry["queueType"] == "RANKED_TFT"), {})


async def get_matchs_by_puuid(session, puuid, count=20):
    return await riot_get(session, f"tft/match/v1/matches/by-puuid/{puuid}/ids?start=0&count={count}")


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


class tft(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot
        self._update_lock = asyncio.Lock()

    @listen()
    async def on_startup(self):
        await asyncio.to_thread(tft_accounts.ensure_schema, engine)
        self.updatetft.start()
        await self.updatetft()

    async def stats_tft(self, player, session, idgames=0, match_id=None):
        match_detail, id_match, puuid = await matchtft_by_puuid(idgames, session, player.puuid, match_id)
        if match_detail is None:
            return None

        summonername = player.name
        id_compte = player.tft_id
        stats_joueur = next(p for p in match_detail['info']['participants'] if p['puuid'] == puuid)

        # classé ?

        thisQId = match_detail['info']['queue_id']
        set_tft = match_detail['info']['tft_set_number']

        if thisQId == 1100:
            thisQ = "RANKED"
        else:
            thisQ = "NORMAL"

        # Durée

        thisTime = int(round(match_detail['info']['game_length'] / 60, 0))

        data_trait = await get_data_trait(session)
        trait_names = {t["trait_id"]: t["display_name"] for t in (data_trait or [])
                       if "trait_id" in t and "display_name" in t}

        # Classement

        classement = stats_joueur['placement']

        df_exists = lire_bdd_perso(
            "SELECT match_id FROM trackertft_stats WHERE match_id=:match AND joueur=:id",
            index_col=None, params={"match": id_match, "id": id_compte})

        # Stats

        last_round = stats_joueur['last_round']
        level = stats_joueur['level']
        gold_restants = stats_joueur['gold_left']
        dmg_total = stats_joueur['total_damage_to_players']

        # Calcul last round

        if last_round < 12:
            first = 2
            second = last_round - 4
        elif last_round < 19:
            first = 3
            second = last_round - 11
        elif last_round < 26:
            first = 4
            second = last_round - 18
        elif last_round < 32:
            first = 5
            second = last_round - 25
        elif last_round < 39:
            first = 6
            second = last_round - 32
        else:
            first = 7
            second = last_round - 39

        last_round = f'{first}-{second}'

        # Stats

        profil = await get_stats_ranked(session, puuid)
        if profil:
            wins, losses = profil["wins"], profil["losses"]
            wr = round(wins / max(wins + losses, 1) * 100, 0)
            tier, rank, lp = profil["tier"], profil["rank"], profil["leaguePoints"]
            change = rank_change(f"{player.tier} {player.rank}", player.LP,
                                 f"{tier} {rank}", lp, dict_rankid)
            difLP = change.daily_label()[0]
            requete_perso_bdd(
                'UPDATE suivitft SET tier=:tier, rank=:rank, "LP"=:lp WHERE "index"=:id',
                {"tier": tier, "rank": rank, "lp": lp, "id": id_compte})

        emote_classement = {1: ':one:',
                            2: ':two:',
                            3: ':three:',
                            4: ':four:',
                            5: ':five:',
                            6: ':six:',
                            7: ':seven:',
                            8: ':eight:'}

        embed = interactions.Embed(
            title=f"** {summonername.upper()} ** vient de finir ** {emote_classement[classement]}ème ** sur tft (R : {last_round}) ({thisQ})", color=player_color(player))

        embed.add_field(name="Durée de la game :",
                        value=f'{thisTime} minutes')

        # Stats
        if profil:
            embed.add_field(name=f'{emote_rank_discord[tier]} {rank} | {lp}LP ({difLP})',
                            value=f'Winrate : **{wr}%** \n', inline=False)

        else:
            embed.add_field(name=f'Non-classe',
                            value=f'En placement', inline=False)

        # embed.add_field(name="Augments : ",
        #                 value=msg_augment, inline=False)

        # on va créer un dataframe pour les sort plus facilement

        df_traits = pd.DataFrame(stats_joueur['traits'])
        if not df_traits.empty:
            df_traits = df_traits.sort_values(by='tier_current', ascending=False)
        
        

        # [0] est l'index
        for set in df_traits.iterrows():
            # Supprime 'Set' suivi de chiffres et '_' ainsi que 'TFT_' suivi de chiffres
            name = re.sub(r'(Set\d+_|TFT\d+_)', '', set[1]['name'])

            name_fr = trait_names.get(set[1]['name'], name)

            tier_current = set[1]['tier_current']
            tier_total = set[1]['tier_total']
            nb_units = set[1]['num_units']

            embed.add_field(
                name=name_fr, value=f"{tier_current} / {tier_total} \nUnités: {nb_units}", inline=True)

        dic_rarity = {0: "1",
                      1: "2",
                      2: "3",
                      4: "4",
                      6: "5",
                      7 : "6",
                      8: "6",
                      9: "5"}

        # pareil ici

        df_mobs = pd.DataFrame(stats_joueur['units'])
        if not df_mobs.empty:
            df_mobs = df_mobs.sort_values(by='tier', ascending=False)
        
        inline=False
        for mob in df_mobs.iterrows():
            monster_name = re.sub(r'tft\d+_', '', mob[1]['character_id'], flags=re.IGNORECASE)  # Remplace TFT suivi de chiffres (insensible à la casse)
                    
            monster_tier = mob[1]['tier']

            monster_emote = emote_champ_discord.get(monster_name.capitalize().replace(" ", ""), monster_name)
            
            def afficher_etoiles(monster_tier):
                return '⭐' * int(monster_tier)
            
            # afficher un nombre de stars en fonction de monster_tier:
            
            rarity = mob[1]['rarity']
            if len(embed.fields) < 25:
                embed.add_field(name=f"{monster_emote} ({dic_rarity.get(rarity, '?')}:moneybag:)",
                                value=afficher_etoiles(monster_tier), inline=inline)
                inline = True

        if len(embed.fields) < 25:
            embed.add_field(name="Stats :bar_chart: : ", value=f':money_with_wings: : **{gold_restants}** | Level : **{level}** | DMG infligés : **{dmg_total}**', inline=False)

        
        embed.set_footer(
            text=f'Version {Version} by Tomlora - Match {id_match}')

      
        if df_exists.empty:
            requete_perso_bdd('''INSERT INTO trackertft_stats(joueur, match_id, mode, top, gold, level, dmg, last_round, set)
        VALUES ( :joueur, :match_id, :mode, :top, :gold, :level, :dmg, :last_round, :set);''',
                {'joueur': id_compte,
                'match_id': id_match,
                'mode': thisQ,
                'top': classement,
                'gold' : gold_restants,
                'level' : level,
                'dmg' : dmg_total,
                'last_round' : last_round,
                'set' : set_tft})
            
            df_traits['joueur'] = id_compte
            df_traits['id'] = id_match
            
            df_mobs['joueur'] = id_compte
            df_mobs['id'] = id_match
            
            
            if not df_traits.empty:
                sauvegarde_bdd(df_traits, 'trackertft_traits', 'append')
            if not df_mobs.empty:
                sauvegarde_bdd(df_mobs, 'trackertft_mobs', 'append')
            

        return embed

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
                embed = await self.stats_tft(players[0], session, idgames)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return await ctx.send("Riot est indisponible. Réessaie dans quelques minutes.")
        if embed is None:
            return await ctx.send("Aucune partie TFT trouvée à cette position.")
        await ctx.send(embeds=embed)

    async def update_player(self, player, session):
        puuid = player.puuid or await resolve_tft_puuid(session, player)
        matches = await get_matchs_by_puuid(session, puuid, count=1)
        latest = matches[0] if matches else None
        if player.tft_id is None:
            # Première observation : ne pas annoncer une partie antérieure à l'inscription.
            profile = await get_stats_ranked(session, puuid) if latest else {}
            await asyncio.to_thread(tft_accounts.link_account, engine, player.tracker_id,
                                    puuid, latest, profile)
            return
        if not latest or latest == player.last_match:
            return

        channels = await asyncio.to_thread(chan_discord, player.server_id)
        if not channels.tft:
            return
        embed = await self.stats_tft(player, session, match_id=latest)
        channel = await self.bot.fetch_channel(channels.tft)
        await channel.send(embeds=embed)
        requete_perso_bdd("UPDATE trackertft SET id=:match WHERE id_compte=:id",
                          {"match": latest, "id": player.tft_id})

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
            if player.tft_id is None:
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
