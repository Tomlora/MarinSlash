import re
import asyncio
import aiohttp
import pandas as pd
import warnings
import interactions
from interactions import SlashCommandOption, Extension, SlashContext, slash_command
from fonctions.lol_season import resolve_season, season_activity
from fonctions.channels_discord import verif_module
from fonctions.permissions import isOwner_slash
from fonctions.gestion_bdd import requete_perso_bdd, lire_bdd_perso
from fonctions.autocomplete import autocomplete_riotid
from fonctions.lol_accounts import guild_account, set_recap_color
from fonctions.match.riot_api import getId_with_puuid, get_summoner_by_riot_id
from utils.emoji import emote_rank_discord
from utils.lol import label_rank, label_tier
from interactions.ext.paginators import Paginator




warnings.simplefilter(action='ignore', category=FutureWarning)
pd.options.mode.chained_assignment = None  # default='warn'


class LolAccount(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot



    @slash_command(name='lol_compte', description='Gère le suivi de tes comptes LoL et TFT')
    async def lol_compte(self, ctx: SlashContext):
        pass

    @lol_compte.subcommand("add",
                           sub_cmd_description="Ajoute le joueur au suivi LoL et TFT",
                           options=[
                               SlashCommandOption(name="riot_id",
                                                  description="Nom du joueur",
                                                  type=interactions.OptionType.STRING,
                                                  required=True),
                                SlashCommandOption(name="riot_tag",
                                                  description="Tag",
                                                  type=interactions.OptionType.STRING,
                                                  required=True)])
    async def loladd(self,
                     ctx: SlashContext,
                     riot_id,
                     riot_tag):

        await ctx.defer(ephemeral=True)
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        server_id, discord_id = int(ctx.guild_id), str(ctx.author.id)
        banned = await asyncio.to_thread(
            lire_bdd_perso, "SELECT discord FROM tracker WHERE discord = :discord AND banned",
            index_col=None, params={"discord": discord_id},
        )
        if not banned.empty or not await asyncio.to_thread(verif_module, "league_ranked", server_id):
            return await ctx.send("Module désactivé pour ce serveur ou tu n'as pas l'autorisation.")

        riot_tag = riot_tag.strip().lstrip("#").upper()
        duplicate = "Ce compte est déjà suivi. Un compte Riot ne peut être inscrit que sur un seul serveur."
        session = aiohttp.ClientSession()
        try:
            # La clé LoL fournit le PUUID du tracker. TFT résout le sien indépendamment.
            me = await get_summoner_by_riot_id(session, riot_id.strip(), riot_tag)
            if not isinstance(me, dict) or not me.get("puuid"):
                status = me.get("status") if isinstance(me, dict) else None
                if isinstance(status, dict) and status.get("status_code") == 404:
                    return await ctx.send("Compte Riot introuvable. Vérifie le pseudo et le tag.")
                return await ctx.send("Riot est indisponible. Réessaie dans quelques minutes.")
            puuid = me["puuid"]
            existing = await asyncio.to_thread(
                lire_bdd_perso, "SELECT id_compte FROM tracker WHERE puuid = :puuid",
                index_col=None, params={"puuid": puuid},
            )
            if not existing.empty:
                return await ctx.send(duplicate)
            last_match = await getId_with_puuid(puuid, session, initial=True)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return await ctx.send("Riot est indisponible. Réessaie dans quelques minutes.")
        finally:
            await session.close()

        riot_id = (me.get("gameName") or riot_id).lower().replace(" ", "")
        riot_tag = (me.get("tagLine") or riot_tag).upper()
        # Publier le compte pour les deux suivis seulement après initialisation de la saison.
        async with season_activity():
            saison = await resolve_season()
            inserted = await asyncio.to_thread(requete_perso_bdd, f"""
                WITH added AS (
                    INSERT INTO tracker ("index", id, discord, server_id, puuid, riot_id, riot_tagline, id_league)
                    VALUES (:riot_id, :id, :discord, :server_id, :puuid, :riot_id, :riot_tagline, 0)
                    ON CONFLICT DO NOTHING
                    RETURNING id_compte
                ), ranked AS (
                    INSERT INTO suivi_s{saison}(
                        "index", wins, losses, "LP", tier, rank, serie,
                        wins_jour, losses_jour, "LP_jour", tier_jour, rank_jour)
                    SELECT id_compte, 0, 0, 0, 'Non-classe', '0', 0, 0, 0, 0, 'Non-classe', '0'
                    FROM added
                )
                INSERT INTO ranked_aram_s{saison}(
                    "index", wins, losses, lp, games, k, d, a, activation,
                    rank, serie, wins_jour, losses_jour, lp_jour, rank_jour)
                SELECT id_compte, 0, 0, 0, 0, 0, 0, 0, true, 'IRON', 0, 0, 0, 0, 'IRON'
                FROM added
            """, {"riot_id": riot_id, "riot_tagline": riot_tag, "puuid": puuid,
                  "id": last_match, "discord": discord_id, "server_id": server_id},
                get_row_affected=True)

        if not inserted:
            return await ctx.send(duplicate)
        await ctx.send(f"{riot_id} #{riot_tag} a été ajouté au suivi LoL et TFT.")

    @lol_compte.subcommand('mes_parametres',
                           sub_cmd_description='Affiche les paramètres du tracker pour mes comptes')
    async def tracker_mes_parametres(self,
                                     ctx: SlashContext):

        await ctx.defer(ephemeral=True)
        df = lire_bdd_perso(
            f'''SELECT index, activation, spec_tracker, challenges, insights, server_id, nb_challenges, affichage, riot_id, riot_tagline, save_records FROM tracker WHERE discord = '{int(ctx.author.id)}' and banned = false ''').transpose()

        
        if df.empty:
            await ctx.send("Tu n'as pas encore ajouté de compte ou tu es banni", ephemeral=True)
        else:
            txt = f'{df.shape[0]} comptes :'
            for joueur, data in df.iterrows():
                guild = await self.bot.fetch_guild(data['server_id'])

                if data['affichage'] == 1:
                    affichage = 'mode classique'
                elif data['affichage'] == 2:
                    affichage = 'mode beta'
                txt += f'\n**{data["riot_id"]} #{data["riot_tagline"]}** ({guild.name}): Tracking : **{data["activation"]}** ({affichage})  | Spectateur tracker : **{data["spec_tracker"]}** | Challenges : **{data["challenges"]}** (bouton paginé) | Insights : **{data["insights"]}** | Records : **{data["save_records"]}**'

            await ctx.send(txt, ephemeral=True)

        # Y a-t-il des challenges exclus ?

        await ctx.send('Défis favoris et exclusions : `/lol_challenges preferences`. '
                       'Pour les modifier : `/lol_challenges suivre`.', ephemeral=True)

    @lol_compte.subcommand('modifier_parametres',
                           sub_cmd_description='Activation/Désactivation du tracker',
                           options=[
                               SlashCommandOption(name='riot_id',
                                                  description="nom ingame",
                                                  type=interactions.OptionType.STRING,
                                                  required=True,
                                                  autocomplete=True),
                               SlashCommandOption(name='riot_tag',
                                                  description="tag",
                                                  type=interactions.OptionType.STRING,
                                                  required=False),
                               SlashCommandOption(name="tracker_fin",
                                                  description="Affiche les récaps de fin de partie LoL et TFT",
                                                  type=interactions.OptionType.BOOLEAN,
                                                  required=False),
                               SlashCommandOption(name="tracker_debut",
                                                  description="Tracker en début de partie",
                                                  type=interactions.OptionType.BOOLEAN,
                                                  required=False),
                               SlashCommandOption(name="tracker_challenges",
                                                  description="Tracker challenges",
                                                  type=interactions.OptionType.BOOLEAN,
                                                  required=False),
                               SlashCommandOption(name='ranked_aram',
                                                   description='Ranked en aram',
                                                   type=interactions.OptionType.BOOLEAN,
                                                   required=False),
                               SlashCommandOption(name="insights",
                                                  description="Insights dans le recap",
                                                  type=interactions.OptionType.BOOLEAN,
                                                  required=False),
                                SlashCommandOption(name="records",
                                                  description="Prendre en compte dans les records",
                                                  type=interactions.OptionType.BOOLEAN,
                                                  required=False)])
    async def tracker_config(self,
                             ctx: SlashContext,
                             riot_id: str,
                             riot_tag: str = None,
                             tracker_fin: bool = None,
                             tracker_debut: bool = None,
                             tracker_challenges: bool = None,
                             ranked_aram: bool = None,
                             insights: bool = None,
                             records: bool = None):
        await ctx.defer(ephemeral=False)
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        try:
            account = await asyncio.to_thread(guild_account, ctx.guild_id, riot_id, riot_tag)
        except ValueError as exc:
            return await ctx.send(str(exc))

        is_owner = str(account["discord"]) == str(ctx.author.id)
        if not is_owner and not await asyncio.to_thread(isOwner_slash, ctx):
            return await ctx.send("Tu n'as pas l'autorisation de modifier ce compte.")

        options = {
            "activation": (tracker_fin, "Suivi de fin de partie LoL et TFT"),
            "spec_tracker": (tracker_debut, "Suivi de début de partie"),
            "challenges": (tracker_challenges, "Suivi des challenges"),
            "insights": (insights, "Insights"),
            "save_records": (records, "Records"),
        }
        changes = {column: value for column, (value, _) in options.items() if value is not None}
        if not changes and ranked_aram is None:
            return await ctx.send("Tu dois choisir une option !")

        # Vérifier à nouveau l’affectation du compte lors de chaque écriture.
        params = {"account": account["id_compte"], "server": int(ctx.guild_id)}
        scope = "id_compte = :account AND server_id = :server"
        if is_owner:
            scope += " AND discord = :discord"
            params["discord"] = account["discord"]
        messages = []
        if changes:
            assignments = ", ".join(f"{column} = :{column}" for column in changes)
            count = await asyncio.to_thread(
                requete_perso_bdd, f"UPDATE tracker SET {assignments} WHERE {scope}",
                {**params, **changes}, get_row_affected=True,
            )
            if not count:
                return await ctx.send("Compte introuvable sur ce serveur.")
            for column, enabled in changes.items():
                suffix = "s" if column in {"insights", "save_records"} else ""
                messages.append(f"{options[column][1]} {'activé' if enabled else 'désactivé'}{suffix}")

        if ranked_aram is not None:
            async with season_activity():
                saison = await resolve_season()
                count = await asyncio.to_thread(
                    requete_perso_bdd,
                    f'UPDATE ranked_aram_s{saison} SET activation = :activation '
                    f'WHERE "index" = (SELECT id_compte FROM tracker WHERE {scope})',
                    {**params, "activation": ranked_aram}, get_row_affected=True,
                )
            if count:
                messages.append(f"Ranked ARAM {'activé' if ranked_aram else 'désactivé'}")
            else:
                messages.append("Compte ARAM introuvable sur ce serveur.")
        await ctx.send("\n".join(messages))

    @tracker_config.autocomplete("riot_id")
    async def autocomplete_trackerconfig(self, ctx: interactions.AutocompleteContext):

        liste_choix = await autocomplete_riotid(int(ctx.guild.id), ctx.input_text)

        await ctx.send(choices=liste_choix)

    @lol_compte.subcommand("color",
                           sub_cmd_description="Modifier la couleur du recap",
                           options=[SlashCommandOption(name="riot_id",
                                                       description="Nom du joueur",
                                                       type=interactions.OptionType.STRING,
                                                       autocomplete=True,
                                                       required=True),
                                    SlashCommandOption(name="rouge",
                                                       description="R",
                                                       type=interactions.OptionType.INTEGER,
                                                       required=True),
                                    SlashCommandOption(name="vert",
                                                       description="G",
                                                       type=interactions.OptionType.INTEGER,
                                                       required=True),
                                    SlashCommandOption(name="bleu",
                                                       description="B",
                                                       type=interactions.OptionType.INTEGER,
                                                       required=True),
                                    SlashCommandOption(name="riot_tag",
                                                       description="Tag",
                                                       type=interactions.OptionType.STRING,
                                                       required=False)
                ])
    async def lolcolor(self,
                       ctx: SlashContext,
                       riot_id: str,
                       riot_tag: str = None,
                       rouge: int = 0,
                       vert: int = 0,
                       bleu: int = 0):

        await ctx.defer(ephemeral=False)

        try:
            account = await asyncio.to_thread(set_recap_color, ctx.guild_id, ctx.author.id,
                                              riot_id, riot_tag, rouge, vert, bleu)
        except ValueError as error:
            return await ctx.send(str(error), ephemeral=True)

        await ctx.send(f"La couleur de {account['riot_id']}#{account['riot_tagline']} a été modifiée.")

    @lolcolor.autocomplete("riot_id")
    async def autocomplete_lolcolor(self, ctx: interactions.AutocompleteContext):

        liste_choix = await autocomplete_riotid(int(ctx.guild.id), ctx.input_text)

        await ctx.send(choices=liste_choix)


    @slash_command(name='lol_list',
                   description='Affiche la liste des joueurs suivis',
                   options=[SlashCommandOption(name='season',
                                               description='14 pour le split en cours, 14_numero split pour un split terminé. Les splits commencent en S14',
                                               type=interactions.OptionType.STRING,
                                               required=False),
                       SlashCommandOption(name='serveur_only',
                                      description='General ou serveur ?',
                                      type=interactions.OptionType.BOOLEAN,
                                      required=False)])
    async def lollist(self,
                      ctx: SlashContext,
                      season : str = None,
                      serveur_only: bool = False):

        if season is not None and not re.fullmatch(r"[0-9]+(?:_[0-9]+)?", season):
            return await ctx.send("Saison invalide. Exemples valides : 17 ou 16_1.", ephemeral=True)

        await ctx.defer()
        async with season_activity():
            season = await resolve_season(season)
            df = lire_bdd_perso(f"""
                SELECT tracker.riot_id, tracker.riot_tagline, suivi.wins, suivi.losses, suivi."LP",
                       suivi.tier, suivi.rank, tracker.server_id
                FROM suivi_s{season} AS suivi
                JOIN tracker ON tracker.id_compte = suivi.index
                WHERE suivi.tier != 'Non-classe' AND tracker.activation AND NOT tracker.banned
                  AND (NOT :server_only OR tracker.server_id = :server_id)
            """, index_col='riot_id', params={"server_only": serveur_only, "server_id": int(ctx.guild_id)})
        if df.empty:
            return await ctx.send("Aucun joueur classé pour cette saison.")
        df = df.transpose().reset_index()

        # Pour l'ordre de passage
        df['tier_pts'] = df['tier'].apply(label_tier)
        df['rank_pts'] = df['rank'].apply(label_rank)

        df['winrate'] = round(df['wins'].astype(int) / (df['wins'].astype(int) + df['losses'].astype(int)) * 100, 1)

        df['nb_games'] = df['wins'].astype(int) + df['losses'].astype(int)

        df.sort_values(by=['tier_pts', 'rank_pts', 'LP'],
                                    ascending=[False, False, False],
                                    inplace=True)

        response = ''.join(
            f'''**{data['riot_id']} #{data['riot_tagline']}** : {emote_rank_discord[data['tier']]} {data['rank']} | {data['LP']} LP | {data['winrate']}% WR ({data['nb_games']} G)\n'''
            for lig, data in df.iterrows())

        
        paginator = Paginator.create_from_string(self.bot, response, page_size=3000, timeout=60)

        paginator.default_title = f'Live feed list Split {season}'
        await paginator.send(ctx)

def setup(bot):
    LolAccount(bot)
