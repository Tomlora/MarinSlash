# Fantasy LoL 2027

## Jouer dans Discord

1. Consulte `/fantasy status` pour voir les effectifs disponibles et la prochaine échéance. Utilise `/fantasy ligues` pour retrouver tes ligues et les inscriptions ouvertes sur le serveur.
2. Crée une ligue avec `/fantasy create` ou rejoins-la avec `/fantasy join`. Donne le numéro de ligue aux autres managers. Le créateur est inscrit automatiquement.
3. À partir de deux managers, le créateur lance `/fantasy draft_start`. Le tirage au sort fixe le premier tour. L’ordre s’inverse ensuite à chacun des neuf tours. `/fantasy draft_pick` suggère les joueurs et équipes encore disponibles. Filtre par nom, poste ou championnat. `/fantasy draft_board` indique à qui de jouer.
4. Après le dernier choix, consulte `/fantasy roster`. Les premiers choix compatibles deviennent titulaires. Pour changer de titulaire, sélectionne un joueur du banc avec `/fantasy remplacer`. Le bot identifie le poste et vérifie la composition avant de valider.
5. `/fantasy calendrier` affiche la semaine en cours ou la prochaine semaine datée pendant une pause. L’option `semaines:0` impose la semaine en cours et `semaines:1` affiche la suivante. Discord affiche les heures dans ton fuseau.
6. Retrouve les points cumulés, les duels et ta contribution par poste dans `/fantasy classement`. L’option `journee` permet de revoir une semaine déjà verrouillée. Le classement reste provisoire tant que des manches sont attendues ou que la semaine est en cours.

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
- Sans série datée dans la semaine ou après deux heures sans actualisation réussie du calendrier, les remplacements et les échanges sont suspendus. Une semaine vide ne consomme aucun tour des duels.

## Règles et formats

Les ligues regroupent de 2 à 8 managers. Chaque manager possède un TOP, un JUNGLE, un MID, un ADC, un SUPPORT, trois remplaçants et une équipe professionnelle. Au moins deux championnats doivent être représentés parmi les cinq titulaires. Le poste et le championnat retenus pour la composition sont ceux du draft. Le banc ne marque aucun point.

Le barème `riot_classic_v1` reste celui de [scoring.py](../fonctions/fantasy/scoring.py) et de `/fantasy rules`. Le mode classique additionne toutes les manches jouées. Le mode normalisé calcule, chaque semaine, la moyenne des manches de chacun des six postes puis additionne les moyennes. Un poste sans manche vaut zéro. Une exemption dans les duels ne retire pas les points du général.

Le calendrier accepte les BO1, BO3 et BO5, les pauses et les semaines où seuls certains championnats jouent. Les phases principales et les playoffs sont inclus. Les qualifications, promotions et barrages sont écartés. Les horaires viennent de Leaguepedia et restent révisables. Les annonces de format servent de référence sans générer de rencontres fictives. Voir [LFL 2027](https://lolesports.com/fr-FR/news/une-nouvelle-re-pour-ligue-franaise-de-league), [format détaillé LFL](https://www.sheepesports.com/fr/articles/lfl-unveils-its-2027-format-with-three-splits-and-a-revamped-nexus-tour/fr), [LEC Winter](https://lolesports.com/fr-FR/news/2027-lec-winter-primer) et [LCS Lock-In](https://lolesports.com/en-US/lolesports/news/lcs-2027-split-1-updates).

## Exploitation

Le bot utilise la connexion PostgreSQL `API_SQL`. Sur une base existante, la première synchronisation applique [la migration additive](../fonctions/fantasy/season_2027.sql) en transaction. Elle conserve les ligues, les drafts et les historiques. Si le compte du bot ne peut pas créer ou modifier ces objets, exécuter ce fichier en transaction avec le propriétaire du schéma avant le démarrage. Sur une **base vide uniquement**, installer d’abord [le socle minimal](../scripts/create_fantasy.sql).

| Travail | Fréquence | Protection |
| --- | --- | --- |
| Calendrier | 30 min | Import des séries 2027 avec heure publiée, conservation des données déjà reçues en cas de réponse partielle |
| Résultats | 15 min | Jusqu’à cinq séries en attente par passage, reprise des manches absentes, identifiant de manche unique |
| Effectifs | 12 h | Import groupé, minimum de 16 équipes LFL, 10 LEC, 8 LCS et les cinq rôles par équipe |

Chaque tâche est vérifiée au démarrage puis toutes les 15 minutes. Les tentatives et erreurs figurent dans `fantasy.sync_job`. Les statistiques proviennent des feuilles de match Leaguepedia associées aux données Riot V5. Une manche sans statistiques complètes reste en attente. Les points sont recalculés à la consultation, sans cumul lors d’une nouvelle lecture. Une correction des statistiques d’une manche déjà importée nécessite une vérification manuelle.

- `/fantasy_db_status` vérifie les colonnes, les volumes et la dernière synchronisation de chaque tâche.
- `/fantasy_update_db` relance les trois tâches, avec un délai de deux minutes entre deux tentatives manuelles.
- Les seuils de disponibilité sont dans [leaguepedia.py](../fonctions/fantasy/providers/leaguepedia.py). Tant qu’un championnat est incomplet, le dernier ensemble validé est conservé. Sans effectifs disponibles, les inscriptions restent possibles.

## Tests

`python -m pytest -q tests/test_fantasy.py tests/test_fantasy_postgres.py` lance les tests. Le test d’intégration nécessite `FANTASY_TEST_DATABASE_URL` vers une base dédiée nommée `fantasy_test` sans schéma `fantasy`. Il crée puis supprime uniquement son schéma de test. Le workflow GitHub Actions fournit PostgreSQL 16 sans connexion au bot ni à Leaguepedia.
