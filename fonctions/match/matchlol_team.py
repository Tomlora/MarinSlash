"""
Classe matchlol - Partie 3: Données d'équipe et comparaisons.

MODIFIÉ: Ajout des listes pour le scoring d'objectifs amélioré:
- thisDamageTurretsListe
- thisDamageObjectivesListe  
- thisTurretsKillsPersoListe
- thisWardsListe
- thisWardsKilledListe
"""

import numpy as np
import pandas as pd
import aiohttp

from fonctions.gestion_bdd import lire_bdd_perso, requete_perso_bdd
from fonctions.lol_modes import ARAM_MAP_MODES
from .scoring_inputs import game_minutes
from .riot_api import get_champion_masteries
from .masteries import get_masteries_old, get_stat_champion_by_player


class MatchLolTeamData:
    """Extension pour les données d'équipe."""

    async def _extract_team_data(self):
        """Extrait les données d'équipe."""
        participants = self.match_detail['info']['participants']
        teams = self.match_detail['info']['teams']
        
        
        if self.thisId > 4:
            participants = participants[5:] + participants[:5]

        # Listes par équipe
        self.allitems = []
        self.thisPseudoListe = []
        self.thisRiotIdListe = []
        self.thisRiotTagListe = []
        self.thisChampIdListe = []
        self.thisChampNameListe = []
        self.thisKillsListe = []
        self.thisDeathsListe = []
        self.thisAssistsListe = []
        self.thisGoldListe = []
        self.thisVisionListe = []
        self.thisMinionListe = []
        self.thisKDAListe = []
        self.thisKPListe = []
        self.thisDamageListe = []
        self.thisDamageRatioListe = []
        self.thisDamageTakenListe = []
        self.thisDamageTakenRatioListe = []
        self.thisDamageSelfMitigatedListe = []
        self.thisDamagePerMinuteListe = []
        self.thisMinionPerMinListe = []
        self.thisVisionPerMinListe = []
        self.thisTankPerMinListe = []
        self.thisLevelListe = []
        self.thisDoubleListe = []
        self.thisTripleListe = []
        self.thisQuadraListe = []
        self.thisPentaListe = []
        self.thisJungleMonsterKilledListe = []
        positions = {'MIDDLE': 'MID', 'BOTTOM': 'ADC', 'UTILITY': 'SUPPORT'}
        self.thisPositionListe = [positions.get(p.get('teamPosition'), p.get('teamPosition') or 'UNKNOWN') for p in participants]
        self.thisParticipantIdListe = [p['participantId'] for p in participants]
        self.thisTeamIdListe = [p['teamId'] for p in participants]
        self.scoring_participants = participants
        self.thisTeamDeaths = sum(p.get('deaths', 0) for p in participants[:5])
        self.thisTeamDeathsOp = sum(p.get('deaths', 0) for p in participants[5:])
        self.thisPuuidListe = []
        self.thisPinkListe = []
        self.allie_feeder = 0
        
        # === NOUVELLES LISTES POUR SCORING OBJECTIFS AMÉLIORÉ ===
        self.thisDamageTurretsListe = []      # Dégâts aux tours
        self.thisDamageObjectivesListe = []   # Dégâts aux objectifs (baron, dragon, tours)
        self.thisTurretsKillsPersoListe = []  # Nombre de tours détruites
        self.thisWardsListe = []              # Wards placées
        self.thisWardsKilledListe = []        # Wards détruites

        # Calcul des totaux d'équipe
        self.thisTeamKills = sum(p['kills'] for p in participants[:5])
        self.thisTeamKillsOp = sum(p['kills'] for p in participants[5:])
        self.thisGold_team1 = sum(p['goldEarned'] for p in participants[:5])
        self.thisGold_team2 = sum(p['goldEarned'] for p in participants[5:])
        self.thisDamage_team1 = sum(p['totalDamageDealtToChampions'] for p in participants[:5])
        self.thisDamage_team2 = sum(p['totalDamageDealtToChampions'] for p in participants[5:])
        self.thisTank_team1 = sum(p['totalDamageTaken'] for p in participants[:5])
        self.thisTank_team2 = sum(p['totalDamageTaken'] for p in participants[5:])

        for i, participant in enumerate(participants):
            # Items
            items = [participant.get(f'item{j}', 0) for j in range(6)] #7 c'est la ward
            self.allitems.append(items)

            # Pseudo et Riot ID
            self.thisPseudoListe.append(participant.get('riotIdGameName', ''))
            self.thisRiotIdListe.append(participant.get('riotIdGameName', ''))
            self.thisRiotTagListe.append(participant.get('riotIdTagline', ''))
            self.thisPuuidListe.append(participant.get('puuid', ''))

            # Champion
            self.thisChampIdListe.append(participant.get('championId', 0))
            self.thisChampNameListe.append(participant.get('championName', ''))

            # Stats principales
            self.thisKillsListe.append(participant.get('kills', 0))
            self.thisDeathsListe.append(participant.get('deaths', 0))
            self.thisAssistsListe.append(participant.get('assists', 0))
            self.thisGoldListe.append(participant.get('goldEarned', 0))
            self.thisVisionListe.append(participant.get('visionScore', 0))
            self.thisMinionListe.append(participant.get('totalMinionsKilled', 0))
            self.thisJungleMonsterKilledListe.append(participant.get('neutralMinionsKilled', 0))
            self.thisLevelListe.append(participant.get('champLevel', 0))
            self.thisPinkListe.append(participant.get('visionWardsBoughtInGame', 0))
            
            # === NOUVELLES EXTRACTIONS POUR SCORING OBJECTIFS ===
            self.thisDamageTurretsListe.append(participant.get('damageDealtToTurrets', 0))
            self.thisDamageObjectivesListe.append(participant.get('damageDealtToObjectives', 0))
            self.thisTurretsKillsPersoListe.append(participant.get('turretKills', 0))
            self.thisWardsListe.append(participant.get('wardsPlaced', 0))
            self.thisWardsKilledListe.append(participant.get('wardsKilled', 0))

            # Multikills
            self.thisDoubleListe.append(participant.get('doubleKills', 0))
            self.thisTripleListe.append(participant.get('tripleKills', 0))
            self.thisQuadraListe.append(participant.get('quadraKills', 0))
            self.thisPentaListe.append(participant.get('pentaKills', 0))

            # Dégâts
            damage = participant.get('totalDamageDealtToChampions', 0)
            damage_taken = participant.get('totalDamageTaken', 0)
            self.thisDamageListe.append(damage)
            self.thisDamageTakenListe.append(damage_taken)
            self.thisDamageSelfMitigatedListe.append(participant.get('damageSelfMitigated', 0))

            # Ratios équipe
            team_damage = self.thisDamage_team1 if i < 5 else self.thisDamage_team2
            team_tank = self.thisTank_team1 if i < 5 else self.thisTank_team2
            self.thisDamageRatioListe.append(damage / team_damage if team_damage > 0 else 0)
            self.thisDamageTakenRatioListe.append(damage_taken / team_tank if team_tank > 0 else 0)

            # Stats par minute
            minutes = game_minutes(self)
            self.thisDamagePerMinuteListe.append(round(damage / minutes, 1) if minutes > 0 else 0)
            self.thisMinionPerMinListe.append(round((participant.get('totalMinionsKilled', 0) + participant.get('neutralMinionsKilled', 0)) / minutes, 1) if minutes > 0 else 0)
            self.thisVisionPerMinListe.append(round(participant.get('visionScore', 0) / minutes, 2) if minutes > 0 else 0)
            self.thisTankPerMinListe.append(round(damage_taken / minutes, 1) if minutes > 0 else 0)

            # KDA
            deaths = participant.get('deaths', 0)
            kills = participant.get('kills', 0)
            assists = participant.get('assists', 0)
            kda = (kills + assists) / deaths if deaths > 0 else kills + assists
            self.thisKDAListe.append(round(kda, 2))

            # KP
            team_kills = self.thisTeamKills if i < 5 else self.thisTeamKillsOp
            kp = int((kills + assists) / team_kills * 100) if team_kills > 0 else 0
            self.thisKPListe.append(kp)


        # Mort maximale d'un coéquipier : on exclut explicitement le joueur tracké.
        ally_deaths = [
            participant.get('deaths', 0)
            for participant in participants[:5]
            if participant.get('puuid') != self.puuid
        ]
        self.thisAllieFeeder = max(ally_deaths, default=0)
        # Alias conservé pour compatibilité avec d'éventuels usages historiques.
        self.thisAlliefeeder = self.thisAllieFeeder
        
        # Stat indiv
        
        self.gold_share = round((self.thisGoldNoFormat / self.thisGold_team1) * 100, 2)

        try:
            self.killsratio = round(self.thisKills / self.thisTeamKills * 100, 2)
        except ZeroDivisionError:
            self.killsratio = 0
            
        try:
            self.deathsratio = round(self.thisDeaths / self.thisTeamKillsOp * 100,2)
        except ZeroDivisionError:
            self.deathsratio = 0
            
        try:
            self.thisKP = int(round((self.thisKills + self.thisAssists) / (self.thisTeamKills), 2) * 100)
        except:
            self.thisKP = 0        
        # Bans
        self.liste_ban = []
        for team in teams:
            for ban in team.get('bans', []):
                champ_id = ban.get('championId', -1)
                if champ_id != -1:
                    champ_name = self.champ_dict.get(str(champ_id), 'Aucun')
                    self.liste_ban.append(champ_name)
                else:
                    self.liste_ban.append('Aucun')

        # Objectifs
        self._extract_objectives(teams, self.thisId)
        
        self.thisBaronPerso = self.match_detail_challenges['teamBaronKills']
        self.thisElderPerso = self.match_detail_challenges['teamElderDragonKills']

    def _extract_objectives(self, teams, id_joueur):
        """Extrait les objectifs des équipes."""
        
        if id_joueur <= 4:
            team = teams[0]['objectives']
        else:
            team = teams[1]['objectives']
            
        self.thisBaronTeam = team['baron']['kills']
        # self.thisElderPerso = team['dragon']['kills']
        self.thisDragonTeam = team['dragon']['kills']
        self.thisHordeTeam = team['horde']['kills']
        self.thisHeraldTeam = team['riftHerald']['kills']
        self.thisTowerTeam = team['tower']['kills']
        self.thisInhibTeam = team['inhibitor']['kills']


        # Dragons détaillés (si timeline disponible)
        self.dragons1, self.dragons2 = [], []
        if hasattr(self, 'data_timeline') and self.data_timeline:
            for frame in self.data_timeline['info']['frames']:
                for event in frame.get('events', []):
                    if event['type'] == 'ELITE_MONSTER_KILL' and event['monsterType'] == 'DRAGON':
                        dragon_type = event.get('monsterSubType', 'DRAGON').replace('_DRAGON', '').lower()
                        killer_team = event.get('killerTeamId', 0)
                        if killer_team == 100:
                            self.dragons1.append(dragon_type)
                        else:
                            self.dragons2.append(dragon_type)

    async def _extract_comparison_data(self):
        """Extrait les comparaisons entre lanes."""
        if self.thisQ in ARAM_MAP_MODES or self.thisQ == "ARENA 2v2":
            self.ecart_top_gold = self.ecart_top_cs = 0
            self.ecart_jgl_gold = self.ecart_jgl_cs = 0
            self.ecart_mid_gold = self.ecart_mid_cs = 0
            self.ecart_adc_gold = self.ecart_adc_cs = 0
            self.ecart_supp_gold = self.ecart_supp_cs = 0
            return

        # Mapping des positions
        position_mapping = {
            'TOP': (0, 5), 'JUNGLE': (1, 6), 'MID': (2, 7),
            'ADC': (3, 8), 'SUPPORT': (4, 9)
        }

        # Trouver les indices par position
        position_indices = {}
        for i, pos in enumerate(self.thisPositionListe):
            if pos in position_mapping:
                team = 0 if i < 5 else 1
                position_indices.setdefault(pos, [None, None])[team] = i

        # Calcul des écarts
        def calc_ecart(pos, stat_liste):
            indices = position_indices.get(pos, [None, None])
            if indices[0] is not None and indices[1] is not None:
                return stat_liste[indices[0]] - stat_liste[indices[1]]
            return 0

        self.ecart_top_gold = calc_ecart('TOP', self.thisGoldListe)
        self.ecart_top_cs = calc_ecart('TOP', [m + j for m, j in zip(self.thisMinionListe, self.thisJungleMonsterKilledListe)])
        self.ecart_top_kills = calc_ecart('TOP', self.thisKillsListe)
        self.ecart_top_deaths = calc_ecart('TOP', self.thisDeathsListe)
        self.ecart_top_assists = calc_ecart('TOP', self.thisAssistsListe)
        self.ecart_top_dmg = calc_ecart('TOP', self.thisDamageListe)

        self.ecart_jgl_gold = calc_ecart('JUNGLE', self.thisGoldListe)
        self.ecart_jgl_cs = calc_ecart('JUNGLE', [m + j for m, j in zip(self.thisMinionListe, self.thisJungleMonsterKilledListe)])
        self.ecart_jgl_kills = calc_ecart('JUNGLE', self.thisKillsListe)
        self.ecart_jgl_deaths = calc_ecart('JUNGLE', self.thisDeathsListe)
        self.ecart_jgl_assists = calc_ecart('JUNGLE', self.thisAssistsListe)
        self.ecart_jgl_dmg = calc_ecart('JUNGLE', self.thisDamageListe)

        self.ecart_mid_gold = calc_ecart('MID', self.thisGoldListe)
        self.ecart_mid_cs = calc_ecart('MID', [m + j for m, j in zip(self.thisMinionListe, self.thisJungleMonsterKilledListe)])
        self.ecart_mid_kills = calc_ecart('MID', self.thisKillsListe)
        self.ecart_mid_deaths = calc_ecart('MID', self.thisDeathsListe)
        self.ecart_mid_assists = calc_ecart('MID', self.thisAssistsListe)
        self.ecart_mid_dmg = calc_ecart('MID', self.thisDamageListe)

        self.ecart_adc_gold = calc_ecart('ADC', self.thisGoldListe)
        self.ecart_adc_cs = calc_ecart('ADC', [m + j for m, j in zip(self.thisMinionListe, self.thisJungleMonsterKilledListe)])
        self.ecart_adc_kills = calc_ecart('ADC', self.thisKillsListe)
        self.ecart_adc_deaths = calc_ecart('ADC', self.thisDeathsListe)
        self.ecart_adc_assists = calc_ecart('ADC', self.thisAssistsListe)
        self.ecart_adc_dmg = calc_ecart('ADC', self.thisDamageListe)

        self.ecart_supp_gold = calc_ecart('SUPPORT', self.thisGoldListe)
        self.ecart_supp_cs = calc_ecart('SUPPORT', [m + j for m, j in zip(self.thisMinionListe, self.thisJungleMonsterKilledListe)])
        self.ecart_supp_kills = calc_ecart('SUPPORT', self.thisKillsListe)
        self.ecart_supp_deaths = calc_ecart('SUPPORT', self.thisDeathsListe)
        self.ecart_supp_assists = calc_ecart('SUPPORT', self.thisAssistsListe)
        self.ecart_supp_dmg = calc_ecart('SUPPORT', self.thisDamageListe)
        
        role_mapping = {
            'TOP' : (self.ecart_top_gold, self.ecart_top_cs, self.ecart_top_kills, self.ecart_top_deaths, self.ecart_top_assists, self.ecart_top_dmg),
            'JUNGLE' : (self.ecart_jgl_gold, self.ecart_jgl_cs, self.ecart_jgl_kills, self.ecart_jgl_deaths, self.ecart_jgl_assists, self.ecart_jgl_dmg),
            'MID' : (self.ecart_mid_gold, self.ecart_mid_cs, self.ecart_mid_kills, self.ecart_mid_deaths, self.ecart_mid_assists, self.ecart_mid_dmg),
            'ADC' : (self.ecart_adc_gold, self.ecart_adc_cs, self.ecart_adc_kills, self.ecart_adc_deaths, self.ecart_adc_assists, self.ecart_adc_dmg),
            'SUPPORT' : (self.ecart_supp_gold, self.ecart_supp_cs, self.ecart_supp_kills, self.ecart_supp_deaths, self.ecart_supp_assists, self.ecart_supp_dmg)
        }
        
        if self.thisPosition in role_mapping:
            gold_diff, self.ecart_cs, self.ecart_kills, self.ecart_morts, self.ecart_assists, self.ecart_dmg = role_mapping[self.thisPosition]
                            
        self.ecart_gold_noformat = gold_diff
        self.ecart_gold = gold_diff
        self.ecart_gold_permin = round(gold_diff / self.thisTime, 2)
        

        self.ecart_gold_team = self.thisGold_team1 - self.thisGold_team2


    async def _extract_masteries(self):
        """Extrait les maîtrises de tous les joueurs."""
        self.mastery_list = []
        self.mastery_level = []

        # for i in range(self.nb_joueur):
        #     puuid = self.thisPuuidListe[i]
        #     champ_id = self.thisChampIdListe[i]

        #     try:
        #         masteries = await get_champion_masteries(self.session, puuid)
        #         champ_mastery = next(
        #             (m for m in masteries if m['championId'] == champ_id),
        #             {'championLevel': 0, 'championPoints': 0}
        #         )
        #         self.mastery_level.append(champ_mastery['championLevel'])
        #         self.mastery_points.append(champ_mastery['championPoints'])
        #     except Exception:
        #         self.mastery_level.append(0)
        #         self.mastery_points.append(0)
        
        for id, tag in zip(self.thisRiotIdListe, self.thisRiotTagListe):
            try:
                id_tag = f'{id}#{tag}'
                masteries_data = await get_masteries_old(id_tag, self.champ_dict, self.session)
                masteries_data.set_index('championId', inplace=True)
                self.mastery_list.append(masteries_data)
            except:
                self.mastery_list.append(pd.DataFrame)

        for masteries_df, championid in zip(self.mastery_list, self.thisChampIdListe):
            try:
                self.mastery_level.append(masteries_df.loc[championid]['level'])
            except:
                self.mastery_level.append(0)
                
    async def _load_items_data(self):
        """Charge les données des items."""
        try:
            import json
            import aiohttp

            url = f"https://ddragon.leagueoflegends.com/cdn/{self.version['n']['item']}/data/fr_FR/item.json"
            async with self.session.get(url) as response:
                data = await response.json()
                self.items_data = data.get('data', {})
        except Exception:
            self.items_data = {}

    async def _load_rank_data(self):
        """Charge les données de rang de tous les joueurs."""
        self.winrate_joueur = {}
        self.winrate_champ_joueur = {}
        self.all_role = {}
        self.role_pref = {}
        self.role_count = {}
        self.dict_serie = {}

        for i in range(self.nb_joueur):
            riot_id = self.thisRiotIdListe[i].lower()
            riot_tag = self.thisRiotTagListe[i].upper()
            key = f'{riot_id}#{riot_tag}'
            champ_name = self.thisChampNameListe[i]

            try:
                # Stats du joueur via API externe (UGG ou Mobalytics)
                if self.moba_ok:
                    stats = await get_stat_champion_by_player(
                        riot_id, riot_tag, champ_name, self.session
                    )
                    if stats:
                        self.winrate_joueur[key] = {
                            'winrate': stats.get('winRate', 0),
                            'nbgames': stats.get('totalMatches', 0)
                        }
                        self.winrate_champ_joueur[key] = stats

                # Maîtrises via championmastery.gg
                masteries_data = await get_masteries_old(riot_id, riot_tag, self.session)
                if masteries_data:
                    self.all_role[riot_id] = masteries_data.get('roles', {})
                    self.role_pref[riot_id] = masteries_data.get('role_pref', {})
                    self.role_count[riot_id] = masteries_data.get('total_games', 0)

                # Série de victoires/défaites
                self.dict_serie[riot_id] = {
                    'count': 0,
                    'mot': 'Victoire',
                    'points': 0
                }

            except Exception:
                self.winrate_joueur[key] = {'winrate': 0, 'nbgames': 0}
                self.winrate_champ_joueur[key] = {}
                self.dict_serie[riot_id] = {'count': 0, 'mot': 'Victoire', 'points': 0}

    async def _calculate_team_averages(self):
        """Calcule les moyennes d'équipe (tier, rank)."""
        self.avgtier_ally = ''
        self.avgrank_ally = ''
        self.avgtier_enemy = ''
        self.avgrank_enemy = ''

        tier_values = {
            'IRON': 1, 'BRONZE': 2, 'SILVER': 3, 'GOLD': 4,
            'PLATINUM': 5, 'EMERALD': 6, 'DIAMOND': 7,
            'MASTER': 8, 'GRANDMASTER': 9, 'CHALLENGER': 10
        }
        tier_names = {v: k for k, v in tier_values.items()}

        ally_tiers = []
        enemy_tiers = []

        for i in range(self.nb_joueur):
            key = f'{self.thisRiotIdListe[i].lower()}#{self.thisRiotTagListe[i].upper()}'
            if key in self.winrate_joueur:
                tier = self.winrate_joueur[key].get('tier', '')
                if tier in tier_values:
                    if i < 5:
                        ally_tiers.append(tier_values[tier])
                    else:
                        enemy_tiers.append(tier_values[tier])

        if ally_tiers:
            avg_ally = round(np.mean(ally_tiers))
            self.avgtier_ally = tier_names.get(avg_ally, '')

        if enemy_tiers:
            avg_enemy = round(np.mean(enemy_tiers))
            self.avgtier_enemy = tier_names.get(avg_enemy, '')
