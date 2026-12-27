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

## Profil, rivalités et bilan du serveur

| Commande | Résultat |
|---|---|
| `/profil` | Ouvre ton profil privé. Utilise `joueur` pour un compte Riot ou `membre` pour un utilisateur Discord. Si plusieurs comptes correspondent, précise `Pseudo#TAG`. |
| `/rivalite joueur1:Marin#EUW joueur2:Zoé#FR` | Compare les résultats Solo/Duo, les lobbys TFT partagés et les duels Fantasy validés. La réponse est privée. |
| `/bilan_hebdo` | Affiche en privé la dernière semaine terminée. Choisis `semaines:2` pour la précédente, jusqu’à 52 semaines. Le menu donne le détail individuel. |
| `/config_bilan_hebdo activer:true` | Un administrateur active la publication dans le salon courant ou la déplace vers celui-ci. Avec `activer:false`, les publications s’arrêtent sur le serveur. |

Le profil et la rivalité utilisent les comptes actifs et non bannis du serveur, la saison Solo/Duo et le set TFT en cours. Les comptes d’un même membre restent distincts. Les résultats Fantasy sont ceux du membre Discord. Seul un participant peut voir une ligue privée dans son profil ou ses comparaisons. Les boutons du profil donnent accès aux parties récentes, au radar LoL et aux écarts de LP sur 7, 14 et 30 jours.

La rivalité indique les victoires et défaites du premier compte, dans la même équipe puis face au second compte. Le KDA par poste correspond au total des éliminations et assistances divisé par le nombre de morts, avec un minimum de un au dénominateur. La courbe sur 30 jours apparaît si chaque compte dispose d’au moins deux relevés exploitables. Chaque ligne part de zéro au dernier rang connu avant la période ou au premier rang disponible. Une variation chiffrée sur toute la période exige un rang de référence de la même saison.

### Publication du lundi

La publication est désactivée par défaut. Une fois activée, le bot publie à partir du lundi à 10 h, heure de Paris. La période va du lundi à 9 h inclus au lundi suivant à 9 h exclu, comme en Fantasy. Une inscription après l’échéance prend effet le lundi suivant. Le bot ignore les semaines sans activité. Il retente l’envoi après 15 minutes en cas d’échec tant que la semaine reste la dernière terminée. Le texte reste disponible si les pièces jointes sont interdites.

Le bilan compte chaque partie classée une seule fois dans le total du serveur. Il s’appuie sur les parties enregistrées, avec les règles suivantes.

- Les MVP correspondent à la première place de l’évaluation du match. Les records battus retiennent les premières places de saison et historiques autorisées par les préférences du joueur. Les égalités et doublons de catégorie dans une partie sont écartés.
- Le duo doit avoir partagé au moins deux parties dans la même équipe et gagné au moins une fois. Le nombre de victoires départage les duos, puis le taux de victoire. La ligne des défaites retient celle avec le plus de morts.
- Le meilleur placement moyen TFT exige trois parties classées datées. Les anciennes parties sans date Riot restent comptées dans les statistiques du set.
- Chaque ligue Fantasy publique a son propre meilleur score. Les journées ouvertes sont signalées comme provisoires. Les nouveaux splits archivés conservent les scores par semaine. Les anciennes archives sans ce détail ne peuvent pas le restituer.

Le menu du bilan relit les données de la période, y compris les corrections et les changements de visibilité. La publication ne mentionne personne. Le bot crée la table PostgreSQL `community_weekly` au démarrage pour conserver le salon choisi, les tentatives et la dernière publication.

## Suivi LoL et TFT

Avec le module LoL actif, `/lol_compte add` accepte aussi les joueurs sans partie LoL.
Chaque compte Riot peut être suivi sur un seul serveur. Les comptes actifs de ce
serveur apparaissent dans `/tftlist`.

Le bot synchronise les comptes toutes les cinq minutes. Il mémorise la dernière partie
des nouveaux comptes sans la publier et conserve l’historique des comptes TFT reconnus.
Après une interruption, le bot parcourt l’historique accessible chez Riot par pages de
20 parties, jusqu’à retrouver la dernière partie traitée ou atteindre la fin de l’historique.
Il traite les parties dans l’ordre et publie un seul récapitulatif par compte et par jeu.
La variation de LP couvre la période depuis le relevé précédent. Pour les anciennes
parties LoL rattrapées, le rang est indiqué comme inconnu. Les filtres habituels des
statistiques restent en vigueur. Les commandes manuelles gardent leurs propres limites.

Si Discord est indisponible, le bot conserve le récapitulatif et réessaie en priorité,
même après redémarrage. Le suivi LoL utilise les tables PostgreSQL `marin_sync` et
`marin_lol_outbox` créées automatiquement. Chaque partie terminée est marquée dans le lot.
Le curseur du compte avance après confirmation de Discord ou si la partie ne donne lieu
à aucune publication. Les tentatives réutilisent un identifiant de message stable.
Si Discord a accepté un message sans renvoyer sa confirmation, un doublon reste possible
au-delà de sa fenêtre de déduplication.

Les administrateurs peuvent consulter [le diagnostic et les alertes](diagnostic.md)
avec `/diagnostic`. Le résultat est privé. Les alertes automatiques sont désactivées par défaut.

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
Le champ `trackertft_stats.played_at` conserve l’heure de la partie fournie par Riot.
Voir [les récaps et statistiques TFT](tft.md) pour `/tft progression`, `/tft historique`, `/tft compositions` et `/tft records`.

## Disponibilité

- `/predict_victory` consulte les prédictions enregistrées. La commande en direct reste masquée tant que `PREDICTIONS_ENABLED` est désactivé.
- `/competition_lol calendrier` affiche les rencontres à venir. Vote en privé avec `/competition_lol pronostic`, puis consulte `/competition_lol mes_votes` et `/competition_lol classement`. [Règles des pronostics et clôture des votes](pronostics.md).
- [Fantasy LoL 2027](fantasy-2027.md) regroupe la LFL, le LEC et les LCS. Commence par `/fantasy status` ou `/fantasy ligues`. La limite commune est affichée dans `/fantasy calendrier`.
- `/fantasy bilan` et `/fantasy accueil` donnent accès au direct, aux suggestions de composition, à la forme, à la note de draft, aux rivalités et au palmarès. `/fantasy echange simuler` estime l’effet d’un échange avant toute offre.
- Le propriétaire du bot peut utiliser `/lol_records_demo` et `/test_api_moba` sur un serveur. Ce dernier diagnostic conserve aussi sa permission Discord de gestion du serveur.
- Le formulaire d'exemple `/my_cool_modal` a été retiré.
