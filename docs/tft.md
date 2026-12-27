# TFT sur Discord

Inscris ton compte avec `/lol_compte add`. Utilise le pseudo complet, par exemple `Marin#EUW`, lorsque plusieurs joueurs portent le même nom. Les commandes recherchent uniquement les comptes suivis et actifs du serveur.

## Lire une partie

`/gametft summonername:Marin` affiche ta dernière partie Riot sans modifier ton historique. L’option `idgames` va de 0 à 19 et remonte une partie à chaque incrément.

Le récap automatique et la consultation manuelle affichent une carte PNG. Elle classe les participants de la partie, normalement huit, et compare leurs niveaux, dégâts, unités, étoiles et synergies actives. Ta ligne est surlignée. En bas de carte, tu retrouves les objets par unité et les optimisations que Riot a fournies. Certaines désignations peuvent rester en anglais. Lorsque le nom d’un adversaire manque, une recherche Riot facultative le complète. En cas d’indisponibilité, son placement sert de repère.

Le rang de la consultation manuelle est le rang actuel. Sur un récap automatique, la variation de LP couvre la période depuis le relevé précédent. Si tu as joué plusieurs parties entre deux annonces, tu reçois un seul récap. Il indique le nombre de parties, de victoires et de top 4, ainsi que le placement moyen. La carte présente la partie la plus récente.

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

Autorise le bot à joindre des fichiers pour afficher les cartes. Si cette permission manque, le bot tente un envoi texte. Avant l’envoi, le bot enregistre le récap dans `trackertft.pending_recap`, y compris les données nécessaires pour redessiner la carte après redémarrage. Si le salon est absent ou Discord indisponible, le bot réessaie automatiquement avec un délai croissant. Les récaps en attente sont traités en priorité, même si la clé Riot manque. Les anciens récaps restent lisibles sans image.

Les tests hors ligne sont dans `tests/test_tft_accounts.py`. Pour les tests PostgreSQL, configure `TFT_TEST_DATABASE_URL` vers une base de test dédiée nommée `tft_test`, puis exécute `python -m pytest -q tests/test_tft_accounts.py`.
