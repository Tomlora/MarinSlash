# Retrouver les commandes Discord

Les nouveaux noms apparaissent après synchronisation des commandes du bot avec Discord.
Les comptes, objectifs, thèmes et récaps déjà enregistrés restent utilisables.

| Ancienne commande | Commande à utiliser |
|---|---|
| `/tftadd` | `/lol_compte add riot_id:Marin riot_tag:EUW` inscrit le compte aux deux jeux. |
| `/lol_ganks` | `/gank resume match_id:123` pour la vue complète ou `/gank events match_id:123` pour la chronologie. Le pseudo est facultatif avec un identifiant. |
| `/lol_stats kills` | `/lol_stats kills` affiche les multikills par défaut. Le choix unique `calcul` disparaît. |
| `/lol_stats solokills` | `/lol_stats kills classement:solokills` affiche le total et la moyenne par partie. |
| `/theme mes_themes` | `/theme liste personnels:true`. Sans filtre, la liste inclut tous les thèmes. |
| `/theme couleur_rapide` | `/theme modifier` accepte une valeur comme `#225588` ou `34,85,136`. Laisser `valeur` vide ouvre le formulaire. |
| `/lol_peak_elo global` | `/lol_peak_elo` affiche le meilleur rang toutes saisons confondues. |
| `/lol_peak_elo saison` | `/lol_peak_elo periode:saison` pour la saison active ou `/lol_peak_elo saison:15` pour une saison précise. |
| `/lol_objectifs cs_min`, `kp`, `kda`, `deaths` | `/lol_objectifs definir` permet de choisir la statistique, puis la cible ou `supprimer:true`. Le récap du jour reste disponible. |
| `/chargement_ancienne_game image`, `resume_complet` | `/chargement_ancienne_game match_id:EUW1_123` renvoie le récap complet. Choisir « Image seule » pour le fichier seul. |
| `/solokilldawn`, `/solokilldjingo` | `/solokill joueur:Dawn` ou `/solokill joueur:Djingo` conserve le visuel de chaque joueur. |
| `/explain scoring`, `/history scoring`, `/baremes scoring` | `/scoring explain`, `/scoring history`, `/scoring baremes`. |

Dans les deux classements de kills, `nb_parties` s'applique par joueur après les filtres.
Avec `grouper:true`, le calcul regroupe les comptes par utilisateur Discord.
Le classement retient ensuite les `top` premiers, 20 par défaut.

## Suivi LoL et TFT

Avec le module LoL actif, `/lol_compte add` accepte aussi les joueurs sans partie LoL.
Chaque compte Riot peut être suivi sur un seul serveur. Les comptes actifs de ce
serveur apparaissent dans `/tftlist`.

Le bot synchronise les comptes toutes les cinq minutes. Il mémorise la dernière partie
des nouveaux comptes sans la publier et conserve l’historique des comptes TFT reconnus.
Après une interruption, il récupère jusqu’à 20 parties récentes et publie un seul
récapitulatif de la dernière. La variation de LP couvre la période depuis le relevé
précédent. Si Discord est indisponible, le bot conserve ce récapitulatif pour le renvoyer.

- Si le module TFT est désactivé, la liste reste commune et la synchronisation TFT
  est suspendue. Un administrateur peut la réactiver avec
  `/modifier_modules parametres:tft activation:true`.
- `/lol_compte modifier_parametres` agit sur le serveur courant. Le réglage
  `tracker_fin` s’applique aux deux jeux.
- `/gametft` consulte une partie et le classement actuel sans modifier le suivi.
- Pour `/gametft`, `/tftstats`, `/tftcompo`, `/tftunits` et `/tftcompare`, le pseudo suffit
  s’il est unique sur le serveur. Sinon, saisis par exemple `Marin#EUW`.
- Un ancien compte uniquement inscrit sur TFT conserve ses données. Ajoute-le au suivi
  LoL pour retrouver ses statistiques sur le serveur.

### Configuration du suivi

Le suivi lit d’abord le PUUID TFT du compte lié dans `trackertft.puuid`. Si ce champ
est renseigné, le bot le réutilise sans interroger le service d’identité de Riot.
S’il manque, le bot retrouve le Riot ID actuel avec la clé LoL et le PUUID LoL,
puis demande le PUUID TFT avec la clé `API_tft` et le Riot ID complet.
Seul ce PUUID TFT permet de retrouver un ancien historique TFT. Il est enregistré
avant la lecture des matchs et du classement, même si celle-ci échoue ensuite.
Si la recherche d’identité échoue, le bot la retente à la prochaine synchronisation.

Au démarrage, le bot ajoute si nécessaire les colonnes `tracker_id` et
`pending_recap` (JSONB) à `trackertft`, ainsi qu’un index unique sur `tracker_id`.
Le lien utilise l’identifiant interne du compte LoL. Chaque jeu garde son propre PUUID.

## Disponibilité

- `/predict_victory` consulte les prédictions enregistrées. La commande en direct reste masquée tant que `PREDICTIONS_ENABLED` est désactivé.
- `/competition_lol calendrier` reste disponible. L'inscription et le vote sont suspendus car les pronostics n'étaient pas enregistrés. Les JO conservent leurs commandes.
- [Fantasy LoL 2027](fantasy-2027.md) regroupe la LFL, le LEC et les LCS. Commence par `/fantasy status` ou `/fantasy ligues`. La limite commune est affichée dans `/fantasy calendrier`.
- Le propriétaire du bot peut utiliser `/lol_records_demo` et `/test_api_moba` sur un serveur. Ce dernier diagnostic conserve aussi sa permission Discord de gestion du serveur.
- Le formulaire d'exemple `/my_cool_modal` a été retiré.
