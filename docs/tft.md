# TFT sur Discord

Inscris ton compte avec `/lol_compte add`. Utilise le pseudo complet, par exemple `Marin#EUW`, lorsque plusieurs joueurs portent le même nom. Les commandes recherchent uniquement les comptes suivis et actifs du serveur.

## Lire une partie

`/gametft summonername:Marin` affiche ta dernière partie Riot sans modifier ton historique. L’option `idgames` va de 0 à 19 et remonte une partie à chaque incrément.

Le récap automatique et la consultation manuelle envoient une seule image. L’en-tête affiche ton icône de profil Riot, ton placement, ton rang avec son emblème, tes LP et ton taux de victoire. Ta ligne est surlignée. Les étoiles jaunes indiquent le niveau de chaque champion et ses objets figurent juste en dessous. À droite, chaque logo de synergie est suivi du nombre d’unités. Les optimisations apparaissent sous le tableau lorsque Riot les fournit.

Les identifiants commençant par `DA_`, comme `DA_Gnar19`, sont des références internes de Riot. Marin utilise le [catalogue TFT de Data Dragon](https://developer.riotgames.com/docs/tft) en français pour afficher les vrais noms ou les icônes. Les commandes de compositions et de champions utilisent ce même catalogue. Si une ressource manque, la carte conserve un nom raccourci ou des initiales, sans ce préfixe. Si le nom d’un adversaire manque, une recherche Riot facultative le complète. En cas d’indisponibilité, son placement sert de repère.

Le rang de la consultation manuelle est le rang actuel. Sur un récap automatique, la variation de LP couvre la période depuis le relevé précédent. Si tu as joué plusieurs parties entre deux annonces, tu reçois un seul récap. Il indique le nombre de parties, de victoires et de top 4, ainsi que le placement moyen. La carte présente la partie la plus récente.

## Pourquoi les dégâts peuvent manquer

Le chiffre mesure les dégâts infligés **aux autres joueurs**. Des parties entières avec huit zéros dans le champ `total_damage_to_players` ont été [signalées à Riot sur le set 18](https://github.com/RiotGames/developer-relations/issues/1187). Sans réponse brute de la partie, on ne peut pas attribuer un ancien zéro à ce problème avec certitude.

Marin conserve un zéro individuel si un autre participant a infligé des dégâts. Si aucun participant n’a de valeur positive ou si la donnée d’un joueur est absente, la carte omet la mesure indisponible et le signale en bas. Les nouvelles parties concernées gardent leur placement et leurs autres statistiques, avec `NULL` dans `trackertft_stats.dmg`. Les moyennes et records ignorent ces valeurs manquantes. Les anciens zéros restent intacts car la base ne conserve pas systématiquement les huit participants.

## Explorer les statistiques

| Commande | Résultat |
| --- | --- |
| `/tft progression joueur:Marin` | Courbe des 20 derniers placements datés, de la partie la plus ancienne à la plus récente. Le fond vert couvre les quatre premières places. |
| `/tft historique joueur:Marin` | Détail des 20 dernières parties datées, les plus récentes en premier, avec heure locale Discord et identifiant Riot. |
| `/tft compositions` | Les dix compositions du serveur ayant le meilleur placement moyen. Trois participations sont nécessaires par défaut. |
| `/tft records` | Nombre de victoires et de parties, meilleure moyenne, meilleur taux de top 4, records de dégâts, d’or restant et de niveau. Les deux indicateurs relatifs exigent cinq parties par défaut. |
| `/tftcompo summonername:Marin` | Compositions personnelles avec nombre de parties, placement moyen et taux de top 1 et de top 4. Utilise `traits:true` pour retrouver les synergies individuelles. |

Les quatre sous-commandes de `/tft` acceptent `set` et `mode`. Par défaut elles utilisent le set configuré et tous les modes. Le filtre classé correspond à la file Riot 1100. Le filtre hors classé rassemble les autres files, enregistrées en base sous `NORMAL`. Les records et les compositions du serveur acceptent aussi `minimum`.

Une composition regroupe les deux synergies actives réunissant le plus d’unités. En cas d’égalité, le palier atteint puis le nom départagent les synergies. L’ordre ne change pas la composition. Une seule synergie active suffit, une partie sans synergie active reste exclue de ce tableau. Chaque participant suivi compte une fois par partie, même si plusieurs jouent ensemble.

## Mise en service

Au démarrage, le rôle PostgreSQL du bot doit pouvoir modifier `trackertft` et `trackertft_stats`, y créer des index et créer la table de suivi `marin_sync`. La colonne nullable `trackertft_stats.played_at` conserve l’heure Riot du match en UTC, issue de `info.game_datetime`. Les matchs sans date fiable restent dans les statistiques par set, mais sont écartés des courbes, de l’historique chronologique et des bilans hebdomadaires.

La première synchronisation est silencieuse. Ensuite, le bot parcourt l’historique Riot par pages de 20 jusqu’au dernier match annoncé ou à la fin de l’historique disponible. Il importe les parties de la plus ancienne à la plus récente. Si Riot s’interrompt, les lots déjà enregistrés restent disponibles et la reprise réutilise leurs placements. Le dernier match annoncé et le rang de référence avancent ensemble après confirmation de l’envoi Discord.

La migration automatique autorise les valeurs manquantes dans `trackertft_stats.dmg`. Le catalogue et les images passent par `ddragon.leagueoflegends.com`, sans jeton Riot, avec un cache mémoire et un délai limité. Le bot privilégie le patch du match. Si Riot n’indique aucune version exploitable, il utilise une archive pour les sets 16 à 18 ou la version actuelle. Pour l’avatar, Marin réutilise l’identifiant présent dans la partie ou interroge le profil TFT du seul compte suivi. Il conserve l’identifiant obtenu pendant six heures en mémoire.

Autorise le bot à joindre des fichiers pour afficher les cartes. Si cette permission manque ou que le rendu échoue, le bot tente un envoi texte avec les objets et le classement. Avant l’envoi, le bot enregistre le récap dans `trackertft.pending_recap`, avec les références des images et les libellés nécessaires pour redessiner la carte après redémarrage. Si le salon est absent ou Discord indisponible, le bot réessaie automatiquement avec un délai croissant. Les récaps en attente sont traités en priorité, même si la clé Riot manque. Les anciens récaps restent lisibles sans image.

Les tests hors ligne sont dans `tests/test_tft_accounts.py`. Pour les tests PostgreSQL, configure `TFT_TEST_DATABASE_URL` vers une base de test dédiée nommée `tft_test`, puis exécute `python -m pytest -q tests/test_tft_accounts.py`.
