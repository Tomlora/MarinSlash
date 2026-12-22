# Format de récapitulatif modern2027

Le récap de fin de partie lit `tracker.recap_format` pour chaque compte. Les formats
`legacy` et `modern` gardent leur rendu. Le choix `modern2027` active la nouvelle
image 1 920 × 1 080 pour RANKED, FLEX, NORMAL et SWIFTPLAY. Les autres modes et les
valeurs inconnues utilisent le rendu historique. Ce réglage concerne les nouvelles
images de fin de partie et laisse les images déjà enregistrées intactes.

## Activation

Si la colonne est absente, trop courte ou limitée aux anciens choix, appliquer
[scripts/enable_modern2027.sql](../scripts/enable_modern2027.sql) sur PostgreSQL.
Le script est réexécutable et ne change aucun choix existant. Il prend en charge
une colonne texte, un `varchar` court, une énumération ou un contrôle de liste
portant uniquement sur `recap_format`.

Après déploiement du code et redémarrage du bot, sélectionner le format pour
le compte voulu en liant `:id_compte` à son identifiant.

```sql
UPDATE tracker
SET recap_format = 'modern2027'
WHERE id_compte = :id_compte
RETURNING id_compte, recap_format, theme;
```

Pour revenir à l'ancien choix, utiliser la même requête avec `'modern'` ou
`'legacy'`. Le bot relit la préférence lors de chaque récap.

## Affichage

- Le KDA moyen reste dans sa carte. Sous le pseudo figurent les moyennes des
  kills, morts et assists.
- Le bandeau compare la partie aux moyennes affichées dans l'en-tête. Le calcul
  de `modern` porte sur le même compte, champion, mode, saison et split, pour les
  parties de plus de 15 minutes. Il inclut la partie si elle est déjà enregistrée
  et remplit ces critères.
- Une flèche indique le sens de variation. Une baisse des morts est favorable.
  À égalité après arrondi, aucune flèche n'apparaît. Sans historique, un tiret
  remplace la moyenne.
- Chaque objectif est affiché dans l'ordre alliés / adversaires, même lorsque
  le joueur appartient à l'équipe rouge. Un tiret indique une valeur inconnue.
- Le choix de `/theme selection` fournit les couleurs du compte. Le rendu peut
  éclaircir ou assombrir le texte pour le contraste. Si le thème est absent
  ou illisible, la palette bleu nuit de l'aperçu prend le relais.

## Profils en RANKED

Les trois formats réservent au plus un badge à droite du pseudo. Le contour
fin et le fond teinté reprennent le style des notes MVP. La couleur du texte
s'ajuste au fond de chaque ligne, y compris celle du joueur suivi, avec un
contraste minimal de 4,5 pour 1. Les autres indications restent dans l'analyse
Discord. Les règles suivent cet ordre de priorité.

| Badge | Interprétation et conditions |
|---|---|
| OTP | Au moins 20 parties sur ce champion et plus de 70 % du total disponible. |
| 1re | Une seule partie comptée sur ce champion et le match présent dans l'historique du compte. |
| FILL? | Autofill probable. Sur plus de 30 parties, le poste joué diffère du poste principal et représente au plus 15 % du total. |
| SM? | Smurf possible. Compte de niveau 30 à 60 et au moins 70 % de victoires sur 20 parties classées ou plus. |

Les statistiques de Mobalytics ou U.GG sont associées au compte par PUUID.
Le badge **1re** porte sur la période couverte par la source. Une ligne absente
ne prouve rien. Le rôle choisi dans la file et le propriétaire du compte sont
inconnus, les deux derniers badges restent donc des estimations.

![Les quatre badges sur une partie fictive, en sombre et en clair](ranked_profils.png)

## Duos probables en RANKED

Deux partenaires possibles partagent un numéro et une couleur. Le repère se
trouve au coin du portrait dans les formats modernes et après le pseudo en
`legacy` pour laisser visible la maîtrise. L'analyse Discord donne leurs noms
et le nombre de parties précédentes jouées ensemble.

Le bot compare les historiques Solo/Duo déjà téléchargés pour les séries de
victoires. Il attend que le match soit présent pour chacun, puis examine les
dix parties distinctes qui précèdent ce match dans chaque historique. Le match
courant et les éventuelles parties ultérieures sont exclus.

* Les deux joueurs doivent être alliés sur le récap et avoir au moins quatre
  parties communes, toutes jouées dans le même camp. Avec Mobalytics, le bot
  retrouve le camp par Riot ID complet. Avec U.GG, il compare le résultat des
  deux comptes sur le même identifiant de partie, hors parties de moins de cinq minutes.
* Un camp indéterminé sur un match commun, une opposition ou plusieurs partenaires
  plausibles pour un même joueur empêchent l'affichage de cette paire.
* Une rencontre répétée peut venir du matchmaking. Le bot ne connaît pas la
  composition du groupe à l'entrée en file. Ces rapprochements restent en
  mémoire pour le récap, sans nouvelle requête ni écriture en base.

![Deux duos fictifs sur le récap, en sombre et en clair](ranked_duos.png)

## Logos des équipes pro en RANKED

L'analyse du lobby reconnaît les comptes EUW par leur Riot ID complet, tag inclus.
Pour chaque joueur reconnu, le récap cherche son équipe (`data_proplayers.team_plug`)
dans le [catalogue local](../img/pro_teams.csv). Le nom ou un alias doit correspondre
en entier, sans tenir compte de la casse, des accents et de la ponctuation. Si le
logo manque, aucun autre club ne le remplace. Chaque camp affiche **PRO**
s'il a au moins un logo d'équipe, ou **INFO** en présence d'un streamer.

Les formats `modern` et `modern2027` utilisent la marge à droite des six objets.
Le format `legacy` rapproche les objets dans le camp concerné. Chaque logo garde
son propre fond opaque clair ou sombre, y compris sur la ligne du joueur suivi.

![Même partie fictive en thème sombre à gauche et clair à droite](pro_teams.png)

Le rôle `Streamer` de `data_proplayers` affiche le
[logo Twitch](https://github.com/simple-icons/simple-icons/blob/develop/icons/twitch.svg)
sur fond violet. Il peut cohabiter avec le club dans la même colonne.
Pour l'attribuer, utiliser `/lol_pro add_joueur` avec le rôle `Streamer` et le
Riot ID complet. Le logo indique le statut de streamer, indépendamment du direct.
Les abonnements aux notifications Twitch ne fournissent aucun identifiant Riot.

![Récap fictif avec Twitch seul et avec un club, en sombre et en clair](ranked_twitch.png)

Les logos proviennent des classements de LoL Esports, notamment en
[LEC](https://lolesports.com/en-US/tournament/115548681802226458/overview)
et en [LFL](https://lolesports.com/en-US/results/116912368898351701/stage/116912368899269206),
ainsi que de LoLPros pour les ligues régionales et les divisions inférieures.
Le catalogue inclut les équipes relevées en 2026 en
[LFL Division 2](https://lolpros.gg/leagues/LFL2/lfl2-summer-2026) et en
[Prime League Division 2](https://lolpros.gg/leagues/PRM2/prm2-spring-2026).
Les équipes premières et leurs académies ont des entrées distinctes.

Pour ajouter ou remplacer un logo, renseigner la colonne `file` du catalogue
avec le nom du fichier de `static.lolesports.com/teams/` ou le chemin de
`media.lolpros.gg/teams/` préfixé par `lolpros/`. Choisir le fond selon le
contraste du logo. Le script `python scripts/build_pro_team_logos.py`
télécharge les vignettes et reconstruit la planche hors du bot.
Vérifier le contraste sur la
[planche obtenue](../img/pro_teams.png) et versionner les deux fichiers ensemble.
Un changement d'alias seul ne nécessite que le CSV. Le bot lit les deux fichiers
au premier récap concerné et les garde en mémoire jusqu'au redémarrage.

## Vérification

Depuis la racine du dépôt, exécuter `python -m pytest -q tests/test_image_modern2027.py`.
Le test de migration utilise une table temporaire sur la base de test
`TEST_POSTGRES_DSN` en CI. Les autres tests fonctionnent hors ligne.
