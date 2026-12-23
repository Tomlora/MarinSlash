# Fantasy LoL 2027

## Jouer dans Discord

1. Consulte `/fantasy status` pour voir les effectifs disponibles et la prochaine échéance. Utilise `/fantasy ligues` pour retrouver tes ligues et les inscriptions ouvertes sur le serveur.
2. Crée une ligue avec `/fantasy create` ou rejoins-la avec `/fantasy join`. Donne le numéro de ligue aux autres managers. Le créateur est inscrit automatiquement.
3. À partir de deux managers, le créateur lance `/fantasy draft_start`. Le tirage au sort fixe le premier tour. L’ordre s’inverse ensuite à chacun des neuf tours. `/fantasy draft_pick` suggère les joueurs et équipes encore disponibles. Filtre par nom, poste ou championnat. `/fantasy draft_board` indique à qui de jouer.
4. Après le dernier choix, consulte `/fantasy roster`. Les premiers choix compatibles deviennent titulaires. Pour changer de titulaire, sélectionne un joueur du banc avec `/fantasy remplacer`. Le bot identifie le poste et vérifie la composition avant de valider.
5. `/fantasy calendrier` affiche la semaine en cours ou la prochaine semaine datée pendant une pause. L’option `semaines:0` impose la semaine en cours et `semaines:1` affiche la suivante. Discord affiche les heures dans ton fuseau.
6. Retrouve les points cumulés, les duels et ta contribution par poste dans `/fantasy classement`. L’option `journee` permet de revoir une semaine déjà verrouillée. Le classement reste provisoire tant que des manches sont attendues ou que la semaine est en cours.

## Gérer son équipe

Ouvre `/fantasy accueil` après la draft. Le tableau de bord privé indique ton rang, ton adversaire, la prochaine échéance et les alertes sur tes titulaires. Les boutons permettent de voir l’adversaire ou d’ouvrir le marché. Le menu donne accès aux autres vues.

| Objectif | Commande et fonctionnement |
| --- | --- |
| Examiner un effectif | `/fantasy roster` avec l’option `manager` affiche les titulaires et le banc d’un autre participant en lecture seule. |
| Comparer deux joueurs | `/fantasy joueur` avec `nom` et éventuellement `comparer` affiche la moyenne 2027, les cinq dernières manches et jusqu’à trois rencontres à venir. |
| Trouver une recrue | `/fantasy marche` filtre par poste et championnat. Sélectionne une recrue, choisis qui libérer et confirme. |
| Recruter directement | `/fantasy recruter` avec `liberer` et `recrue` exécute le mouvement immédiatement. |
| Étudier la journée | `/fantasy bilan` donne accès aux duels, aux manches, à l’équipe type de la ligue et à la simulation. Précise `journee` pour remonter dans le temps. |
| Relire la saison | Les vues Records et Archives du bilan affichent les meilleures journées, les choix de draft les plus productifs, les points laissés sur le banc et les champions. L’option `page` parcourt les archives ou le détail des manches. |

Le marché fonctionne sans budget ni file d’attente. La première transaction valide obtient la recrue. Un joueur remplace un joueur et une équipe remplace une équipe. Le poste libéré et la diversité des titulaires doivent rester valides. Une libération annule les offres en attente sur ce choix. Le joueur libéré est immédiatement disponible.

La simulation cherche la meilleure composition légale de chaque manager avec son effectif de chaque semaine. Elle affiche le gain possible et le général théorique sans modifier les points officiels.

## Échanger avec un autre manager

**Un joueur contre un joueur ou une équipe professionnelle contre une équipe professionnelle.** Les lots et les échanges mixtes sont refusés.

1. Lance `/fantasy echange proposer`, indique la ligue et le manager, puis sélectionne ce que tu donnes et ce que tu souhaites recevoir. Le bot prévient le destinataire en message privé si Discord le permet.
2. Consulte `/fantasy echange liste` pour retrouver tes offres en cours même si les messages privés sont désactivés. Chaque nom de manager est suivi de ce qu’il donne.
3. Le destinataire utilise `/fantasy echange accepter` ou `/fantasy echange refuser`. L’expéditeur peut retirer son offre avec `/fantasy echange annuler`. Le numéro de l’offre est proposé automatiquement.
4. Après acceptation, vérifie `/fantasy roster`. Les échanges entre postes différents sont possibles si les deux effectifs restent valides. Si nécessaire, un remplaçant prend le poste laissé libre. Le bot vérifie les deux compositions au moment de proposer puis au moment de conclure.
5. Tous les membres du serveur peuvent consulter les échanges conclus avec `/fantasy echange liste historique:true`. Les offres en cours sont visibles uniquement des deux managers concernés.

Les offres expirent au premier match de la semaine. Une acceptation rend caduques les autres offres concernant les deux joueurs ou équipes transférés. Les points des semaines précédentes restent acquis à leur propriétaire de l’époque.

## Échéance commune

Une semaine va du lundi à 9 h au lundi suivant à 9 h, heure de Paris. Ce découpage garde les matchs américains du dimanche soir dans la même journée Fantasy, y compris au changement d’heure.

**Le premier match de la semaine fige tout le monde.** Si la LFL commence mercredi à 18 h, les changements LEC et LCS ferment aussi mercredi à 18 h. Un manager ne peut donc pas mettre un titulaire sur le banc après avoir vu ses points. La composition est conservée d’une semaine à l’autre sans action du manager.

- Un report ou une annulation ne repousse jamais une limite déjà enregistrée. Une série annulée ne rapporte aucun point. Toutes les manches d’une série relèvent de la semaine de son horaire programmé.
- Un début réel plus tôt ou une publication tardive peut avancer la clôture. Le calcul relit les joueurs en place strictement avant cette limite dans `roster_history`. Une modification enregistrée entre les deux horaires ne rapporte donc rien pour la semaine écoulée.
- Un draft terminé à la limite ou après elle ne donne aucun point rétroactif. La première journée jouée est la suivante avec des matchs.
- Sans série datée ou si un seul des trois championnats n’a pas de calendrier actualisé depuis moins de deux heures pour cette semaine, les remplacements, recrutements et échanges sont suspendus. Une semaine vide ne consomme aucun tour des duels.

## Règles et formats

Les ligues regroupent de 2 à 8 managers. Chaque manager possède un TOP, un JUNGLE, un MID, un ADC, un SUPPORT, trois remplaçants et une équipe professionnelle. Au moins deux championnats doivent être représentés parmi les cinq titulaires. Le poste et le championnat retenus pour la composition sont ceux enregistrés à la draft ou lors du recrutement. Le banc ne marque aucun point.

Le barème `riot_classic_v1` reste celui de [scoring.py](../fonctions/fantasy/scoring.py) et de `/fantasy rules`. Le mode classique additionne toutes les manches jouées. Le mode normalisé calcule, chaque semaine, la moyenne des manches de chacun des six postes puis additionne les moyennes. Un poste sans manche vaut zéro. Une exemption dans les duels ne retire pas les points du général.

Le calendrier accepte les BO1, BO3 et BO5, les pauses et les semaines où seuls certains championnats jouent. Les phases principales et les playoffs sont inclus. Les qualifications, promotions et barrages sont écartés. Les horaires viennent de Leaguepedia et restent révisables. Les annonces de format servent de référence sans générer de rencontres fictives. Voir [LFL 2027](https://lolesports.com/fr-FR/news/une-nouvelle-re-pour-ligue-franaise-de-league), [format détaillé LFL](https://www.sheepesports.com/fr/articles/lfl-unveils-its-2027-format-with-three-splits-and-a-revamped-nexus-tour/fr), [LEC Winter](https://lolesports.com/fr-FR/news/2027-lec-winter-primer) et [LCS Lock-In](https://lolesports.com/en-US/lolesports/news/lcs-2027-split-1-updates).

## Duels, corrections et fin de saison

Seules les journées validées alimentent le classement des confrontations. Une victoire vaut 3 points, un nul 1, une défaite ou une exemption 0. Le départage utilise la différence de points Fantasy dans les duels, puis les points marqués dans ces duels. En cas d’égalité complète, les managers partagent le titre. Le général aux points Fantasy reste consultable séparément.

Une journée est figée après la fin de la semaine, avec les trois calendriers principaux à jour, les séries terminées, toutes les manches attendues importées et les effectifs complets. Les corrections suivantes sont réservées au propriétaire.

1. Consulte `/fantasy bilan` dans la vue des manches et relève le numéro de manche et le nom du joueur ou de l’équipe.
2. Pour une journée déjà figée, utilise `/fantasy gestion saison` avec l’action `rouvrir` et son numéro de journée.
3. Utilise `/fantasy gestion corriger` avec `manche`, `nom`, `champ`, `valeur` et `motif`. La valeur remplace la statistique dans cette saison uniquement. L’auteur, le motif et la date sont conservés.
4. Vérifie le classement puis choisis `valider` dans `/fantasy gestion saison`. Une journée rouverte reste provisoire jusqu’à cette validation explicite.
5. Pour clôturer le split, choisis `terminer` avec confirmation une fois toutes les journées commencées validées. L’archivage est définitif. L’action `split` avec un nouveau nom rouvre les inscriptions en conservant les managers. Les choix repartent à zéro.

## Organisation et notifications

- Un manager peut utiliser `/fantasy quitter` avant la draft. Le propriétaire peut exclure un inscrit avant la draft, transférer la propriété à un autre manager ou confier la place d’un absent à un nouveau membre avec `/fantasy gestion manager`. Le successeur garde l’effectif et les points. Les offres en cours du manager remplacé sont annulées.
- Avec `/fantasy draft_start`, l’option `secondes` fixe le délai par choix de 30 à 1 800 secondes, 120 par défaut. À expiration, le bot choisit un élément valide en privilégiant les postes manquants. Il vérifie les tours toutes les dix secondes.
- `/fantasy gestion draft` permet de suspendre la draft, de la reprendre avec un délai complet ou de l’annuler avec confirmation. L’annulation supprime ses choix et rouvre les inscriptions. Une draft existante sans chronomètre reçoit un délai au prochain choix ou à la reprise.
- `/fantasy gestion salon` permet de choisir le salon courant ou de désactiver les annonces. Par défaut, le salon de lancement reçoit le début de la draft, les tours, un rappel dans les deux heures avant verrouillage et le bilan de la semaine avec duels, MVP et classement. Le bot doit pouvoir y écrire.
- Avec les annonces activées, les alertes individuelles passent en message privé si Discord l’autorise. Elles signalent les titulaires hors effectif, annoncés remplaçants ou sans match identifié. Ces indications dépendent des effectifs publiés et des noms d’équipes du calendrier.

## Exploitation

Le bot utilise la connexion PostgreSQL `API_SQL`. La première synchronisation installe en transaction [le calendrier et les scores](../fonctions/fantasy/season_2027.sql), puis [les outils de gestion](../fonctions/fantasy/operations.sql). Les ligues, drafts et historiques existants sont conservés. Si le bot ne peut pas modifier le schéma, le propriétaire PostgreSQL doit appliquer les migrations manquantes dans cet ordre. Sur une **base vide uniquement**, installer d’abord [le socle minimal](../scripts/create_fantasy.sql).

| Travail | Fréquence | Protection |
| --- | --- | --- |
| Calendrier | 30 min | Import des séries 2027 avec heure publiée, conservation des données déjà reçues en cas de réponse partielle |
| Résultats | 15 min | Jusqu’à cinq séries en attente par passage, reprise des manches absentes, identifiant de manche unique |
| Effectifs | 12 h | Import groupé, minimum de 16 équipes LFL, 10 LEC, 8 LCS et les cinq rôles par équipe |

Les trois imports sont vérifiés au démarrage puis toutes les 15 minutes. Les tentatives et erreurs figurent dans `fantasy.sync_job`. La fraîcheur du calendrier est suivie séparément pour chaque championnat dans `fantasy.schedule_coverage`. Si Leaguepedia est indisponible ou omet un championnat, le bot consulte [le calendrier LoL Esports](https://lolesports.com/en-US/schedule) pour les horaires de secours. La validation des journées attend le retour de la source principale.

Les statistiques proviennent des feuilles de match Leaguepedia associées aux données Riot V5. Une manche sans statistiques complètes reste en attente. Les points provisoires sont recalculés à la consultation. Les résultats validés sont relus depuis `fantasy.round_report`.

- `/fantasy_db_status` vérifie les colonnes, les volumes et la dernière synchronisation de chaque tâche.
- `/fantasy_update_db` relance les trois tâches, avec un délai de deux minutes entre deux tentatives manuelles.
- Les seuils de disponibilité sont dans [leaguepedia.py](../fonctions/fantasy/providers/leaguepedia.py). Tant qu’un championnat est incomplet, le dernier ensemble validé est conservé. Sans effectifs disponibles, les inscriptions restent possibles.

## Tests

`python -m pytest -q tests/test_fantasy.py tests/test_fantasy_postgres.py` lance les tests. Le test d’intégration nécessite `FANTASY_TEST_DATABASE_URL` vers une base dédiée nommée `fantasy_test` sans schéma `fantasy`. Il crée puis supprime uniquement son schéma de test. Le workflow GitHub Actions fournit PostgreSQL 16 sans connexion au bot ni à Leaguepedia.
