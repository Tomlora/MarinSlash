# Fantasy LoL 2027

Tu peux aussi [jouer sur le site Fantasy](fantasy-web.md) avec ton compte Discord. Les deux interfaces partagent les mêmes ligues, scores, offres et effectifs. La draft initiale se joue sur une seule interface pour tout le groupe. Une draft lancée ou programmée depuis Discord reste sur Discord. Sur le site, le propriétaire choisit le lieu des sélections.

## Jouer dans Discord

1. Consulte `/fantasy status` pour voir les effectifs disponibles et la prochaine échéance. Utilise `/fantasy ligues` pour retrouver tes ligues et les inscriptions ouvertes sur le serveur.
2. Crée une ligue avec `/fantasy create` ou rejoins-la avec `/fantasy join`. Donne le numéro de ligue aux autres managers. Le créateur est inscrit automatiquement.
3. Dès que deux managers sont inscrits et que la première synchronisation des effectifs 2027 a réussi, le créateur peut lancer `/fantasy draft_start`. Le tirage au sort fixe le premier tour. L’ordre s’inverse ensuite à chacun des neuf tours. `/fantasy draft_pick` suggère les joueurs et équipes encore disponibles. Filtre par nom, poste ou championnat. `/fantasy draft_board` indique à qui de jouer.
4. Après le dernier choix, consulte `/fantasy roster`. Les premiers choix compatibles deviennent titulaires. Pour changer de titulaire, sélectionne un joueur du banc avec `/fantasy remplacer`. Le bot identifie le poste et vérifie la composition avant de valider.
5. `/fantasy calendrier` affiche la semaine en cours ou la prochaine semaine datée pendant une pause. L’option `semaines:0` impose la semaine en cours et `semaines:1` affiche la suivante. Discord affiche les heures dans ton fuseau.
6. Retrouve les points cumulés, les duels et ta contribution par poste dans `/fantasy classement`. L’option `journee` permet de revoir une semaine déjà verrouillée. Le classement reste provisoire tant que des manches sont attendues ou que la semaine est en cours.

## Tester sans inscription

`/fantasy club demo` simule une saison de 2 à 8 managers et de 1 à 52 journées. La draft en serpent, les compositions, les duels et le palmarès sont calculés en mémoire avec des données fictives. Les deux cartes PNG sont jointes au résultat privé. Cette commande ne crée aucune ligue ni notification.

## Accès et préparation de la draft

- Pour protéger une nouvelle ligue, active `prive` dans `/fantasy create`. Communique le numéro et le code aux invités. Ils utilisent `/fantasy join` avec `code`. Une ligue privée reste masquée aux non-inscrits. `/fantasy gestion ligue` permet de renouveler le code ou de rendre l’accès public.
- Dans une ligue privée, active les annonces dans un salon dont les permissions Discord sont réservées aux participants avec `/fantasy gestion salon`. Le bot ne modifie pas les permissions du salon.
- Programme la draft avec `/fantasy gestion programmer` en indiquant une date comme `15/01/2027 20:30` en heure de Paris. Les participants inscrits, y compris ceux qui arrivent après la programmation, reçoivent une invitation si les annonces et les MP sont disponibles. La valeur `annuler` retire la programmation. Si les conditions manquent à l’heure prévue, le bot annonce le report. Le propriétaire peut alors choisir un nouveau créneau.
- Avec `/fantasy club favoris`, ajoute jusqu’à 15 joueurs ou équipes par ordre de préférence. Dès que ton délai expire, tu peux encore consulter tes favoris mais tu dois attendre le choix automatique pour les modifier. Le bot retient le premier choix libre et légal puis utilise la sélection automatique habituelle si aucun favori ne convient.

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

Pendant le verrouillage, `/fantasy club plan` prépare la semaine suivante. Choisis un remplaçant par poste, répète la commande pour ajouter d’autres postes, ou consulte le plan sans argument. L’option `effacer` le réinitialise.

À l’ouverture de la semaine suivante, le bot vérifie la disponibilité des joueurs, l’échéance et la composition finale. Il applique tous les remplacements au même instant ou annule tout le plan. L’ordre de lecture des postes ne change donc pas la validité du plan. Le plan expire si la semaine passe sans fenêtre valide. Une opération manuelle sur l’effectif retire le plan restant.

`/fantasy club carte` produit une carte PNG privée de ta composition ou des résultats d’une journée. Sans numéro de journée, la commande prend ton effectif actuel ou les derniers duels. Les résultats hebdomadaires sont aussi publiés dans le salon configuré avec une carte si le bot peut joindre des fichiers.

Dans `/fantasy bilan`, les vues Mercato, Managers, Corrections et Notifications sont paginées. Les trois journaux conservent les actions avec l’identité de l’auteur au moment du mouvement. Le remplaçant hérite des points de la place. La boîte privée regroupe les annonces et tes événements personnels même si tes MP sont fermés. Les événements antérieurs à l’installation du journal ne sont pas reconstitués.

La vue Pronostics estime les chances des prochains adversaires à partir des cinq dernières journées validées. On compare leurs scores de chaque journée, avec un demi-point pour une égalité et une victoire fictive de chaque côté pour limiter les extrêmes. Sans historique, le bot s’abstient. Le rappel avant verrouillage inclut ces estimations indicatives. Elles ne donnent aucun point.

La simulation cherche la meilleure composition légale de chaque manager avec son effectif de chaque semaine. Elle affiche le gain possible et le général théorique sans modifier les points officiels.

## Suivre la journée et préparer la suivante

Retrouve les six vues ci-dessous dans le menu de `/fantasy accueil` ou avec le paramètre `vue` de `/fantasy bilan`. Les réponses sont privées. Dans une ligue privée, le bot vérifie l’inscription du demandeur à chaque consultation. L’assistant et la simulation d’échange sont réservés aux managers de la ligue active.

| Vue | Ce que tu peux consulter |
| --- | --- |
| Journée en direct | Scores des duels, écarts, exemptions et détail de tes titulaires. **Actualiser les scores** relit les manches importées. Les imports de résultats sont programmés toutes les 15 minutes. Utilise `journee` pour voir une journée précise. |
| Classement de forme | Moyenne Fantasy sur les cinq dernières journées validées du split, ou moins en début de saison. Les scores pendant une exemption comptent. Les égalités partagent le même rang. |
| Note de la draft | Chaque choix est comparé en points aux autres choix du même poste, équipe pro comprise. Une victoire vaut 10, un nul 5 et une défaite 0. La note du manager est la moyenne des notes de ses choix. Le bot relève jusqu’à trois bonnes affaires à partir du cinquième tour. |
| Composition suggérée | Les cinq joueurs et l’équipe pro qui maximisent la projection de la prochaine journée jouable, en respectant les postes et les deux championnats obligatoires. La flèche indique qui faire entrer. |
| Rivalités entre managers | Bilan des rencontres validées dans la ligue, tous splits confondus. Chaque ligne donne les victoires, nuls, défaites et l’écart cumulé du premier manager. Les exemptions sont exclues. |
| Palmarès de la ligue | Titres, splits joués, trophées et points cumulés des saisons archivées. Un titre partagé revient à chacun des vainqueurs. |

Pour la draft, les points suivent le choix d’origine même après un échange. Le bot compte chaque journée validée où le choix figure dans un effectif de la ligue, y compris sur le banc. Une journée passée sur le marché apporte zéro point.

Les vues Rivalités et Palmarès acceptent `page` pour parcourir dix lignes à la fois. Lors d’un remplacement, le nouveau manager hérite des résultats de sa place pour le split en cours. Les identifiants Discord sont figés à la clôture du split. Les anciennes archives sans détail des duels alimentent encore le palmarès. La vue Rivalités signale combien de ces archives sont exclues.

### Simuler un échange

Avec `/fantasy echange simuler`, renseigne la ligue, le manager, le choix que tu donnes et celui que tu reçois. Le bot vérifie les deux effectifs avec les règles des échanges puis compare, pour chacun, la projection des titulaires avant et après le transfert ainsi que celle des meilleures compositions possibles. La simulation ne modifie aucun effectif et ne contacte personne. Utilise `/fantasy echange proposer` pour envoyer une offre pendant la fenêtre autorisée.

L’assistant et la simulation utilisent la semaine ouverte ou, après le verrouillage, la prochaine semaine datée. Ils attendent un calendrier à jour. Pour chaque joueur et équipe, le bot calcule la moyenne des cinq dernières manches disponibles en 2027, avec les corrections du split. En mode classique, cette moyenne est multipliée par le nombre minimal de manches prévues pour les séries identifiées, soit une pour un BO1, deux pour un BO3 et trois pour un BO5. Un format inconnu compte pour une manche. En mode normalisé, le bot garde la moyenne par poste.

Ces projections supposent que le joueur participe à chaque série identifiée de son équipe actuelle. Un remplaçant annoncé peut rester sur le banc. Un choix sans historique, sans série identifiée ou hors effectif compte pour zéro. Si aucune projection n’est disponible, le bot le signale. Les estimations restent indicatives et ne changent ni les scores officiels ni la composition.

## Échanger avec un autre manager

**Un joueur contre un joueur ou une équipe professionnelle contre une équipe professionnelle.** Les lots et les échanges mixtes sont refusés.

1. Lance `/fantasy echange proposer`, indique la ligue et le manager, puis sélectionne ce que tu donnes et ce que tu souhaites recevoir. Le bot enregistre l’offre et met en attente un message privé pour le destinataire. Avant chaque envoi, il vérifie que l’offre est toujours ouverte et que la journée n’est pas verrouillée.
2. Consulte `/fantasy echange liste` pour retrouver tes offres en cours même si les messages privés sont désactivés. Chaque nom de manager est suivi de ce qu’il donne.
3. Le destinataire utilise `/fantasy echange accepter` ou `/fantasy echange refuser`. L’expéditeur peut retirer son offre avec `/fantasy echange annuler`. Le numéro de l’offre est proposé automatiquement.
4. Après acceptation, vérifie `/fantasy roster`. Les échanges entre postes différents sont possibles si les deux effectifs restent valides. Si nécessaire, un remplaçant prend le poste laissé libre. Le bot vérifie les deux compositions au moment de proposer puis au moment de conclure.
5. Consulte les échanges conclus avec `/fantasy echange liste historique:true`. Dans une ligue publique, tout le serveur y a accès. Dans une ligue privée, seuls les inscrits ont accès à cet historique et au détail des tours de draft. Les offres en cours sont visibles uniquement des deux managers concernés.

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

Seules les journées validées alimentent le classement des confrontations. Une victoire vaut 3 points, un nul 1 et une défaite 0. Le classement compare les points par duel joué, puis la différence moyenne et enfin les points Fantasy moyens par duel. Les exemptions sont exclues des trois calculs. Une place sans duel a une moyenne de zéro. En cas d’égalité complète, les managers partagent le titre. Le général aux points Fantasy reste consultable séparément.

Une journée est figée après la fin de la semaine, avec les trois calendriers principaux à jour, les séries terminées, toutes les manches attendues importées et les effectifs complets. Les corrections suivantes sont réservées au propriétaire.

1. Consulte `/fantasy bilan` dans la vue des manches et relève le numéro de manche et le nom du joueur ou de l’équipe.
2. Pour une journée déjà figée, utilise `/fantasy gestion saison` avec l’action `rouvrir` et son numéro de journée. Le bot vérifie qu’il peut encore recalculer la journée complète. Si son unique série a été annulée ou qu’une manche manque, il refuse la réouverture et conserve le résultat validé.
3. Utilise `/fantasy gestion corriger` avec `manche`, `nom`, `champ`, `valeur` et `motif`. La valeur remplace la statistique dans cette saison uniquement. L’auteur, le motif et la date sont conservés.
4. Vérifie le classement puis choisis `valider` dans `/fantasy gestion saison`. Une journée rouverte reste provisoire jusqu’à cette validation explicite.
5. Pour clôturer le split, choisis `terminer` avec confirmation une fois toutes les journées commencées validées. L’archivage est définitif. L’action `split` avec un nouveau nom rouvre les inscriptions en conservant les managers. Les choix repartent à zéro.

À la revalidation, le bot met à jour le récapitulatif Discord et sa carte si le message est encore accessible. Sinon il publie un rectificatif. À la clôture du split, quatre distinctions honorifiques sont enregistrées dans les archives et annoncées dans le salon. Elles récompensent le titre en duel, le meilleur total Fantasy, la meilleure journée et le coaching le plus proche de la composition optimale sur la saison. Tous les ex æquo sont récompensés, sans ajouter de points.

## Organisation et notifications

- Un manager peut utiliser `/fantasy quitter` avant la draft. Le propriétaire peut exclure un inscrit avant la draft, transférer la propriété à un autre manager ou confier la place d’un absent à un nouveau membre avec `/fantasy gestion manager`. Le successeur garde l’effectif et les points. Les offres en cours du manager remplacé sont annulées.
- Avec `/fantasy draft_start`, l’option `secondes` fixe le délai par choix de 30 à 1 800 secondes, 120 par défaut. À expiration, le bot choisit un élément valide en privilégiant les postes manquants. Il vérifie les tours toutes les dix secondes.
- `/fantasy gestion draft` permet de suspendre la draft, de la reprendre avec un délai complet ou de l’annuler avec confirmation. L’annulation supprime ses choix et rouvre les inscriptions. Une draft existante sans chronomètre reçoit un délai au prochain choix ou à la reprise.
- `/fantasy gestion salon` permet de choisir le salon courant ou de désactiver les annonces. Par défaut, le salon de lancement reçoit le début de la draft, les tours, un rappel dans les deux heures avant verrouillage et le bilan de la semaine avec duels, MVP et classement. Le bot doit pouvoir y écrire.
- Avec les annonces activées, les alertes individuelles passent en message privé si Discord l’autorise. Elles signalent les titulaires hors effectif, annoncés remplaçants ou sans match identifié. Ces indications dépendent des effectifs publiés et des noms d’équipes du calendrier.
- En cas de refus de Discord ou de panne, le bot réessaie après 2, 4, 8, 16 puis 32 minutes, ensuite toutes les heures jusqu’à l’échéance. Après un redémarrage, il reprend les messages encore valides. Une notification expirée reste consultable dans la boîte du manager.

- Une exclusion bloque la réinscription jusqu’à la levée de l’exclusion dans `/fantasy gestion manager`. Un administrateur du serveur peut utiliser `/fantasy_reprise` pour désigner un autre manager inscrit si Discord confirme l’absence du propriétaire. La reprise est journalisée.
- Dans `/fantasy gestion ligue`, l’annulation confirmée retire une ligue abandonnée des listes, ferme les opérations et conserve ses historiques. Elle est définitive.
- Un administrateur peut activer `/fantasy_alertes` dans son salon de supervision. Le bot signale une fois par jour et par ligue les imports en échec ou les manches rejetées depuis deux heures, les séries incomplètes après douze heures et les journées ouvertes six heures après leur fin. Le propriétaire retrouve ces alertes dans ses notifications.

## Exploitation

Le bot utilise la connexion PostgreSQL `API_SQL`. Sur une **base vide uniquement**, installer d’abord [le socle minimal](../scripts/create_fantasy.sql). À la première synchronisation, le bot applique automatiquement les migrations manquantes dans une même transaction. Si le rôle du bot ne peut pas modifier le schéma, le propriétaire PostgreSQL peut les appliquer dans cet ordre.

1. [Calendrier et scores](../fonctions/fantasy/season_2027.sql)
2. [Outils de gestion](../fonctions/fantasy/operations.sql)
3. [Extension de ligue](../fonctions/fantasy/club.sql)
4. [Reprise des anciennes drafts](../fonctions/fantasy/draft_history.sql) · version 3 de `fantasy.operation_version`
5. [Suivi des envois Discord](../fonctions/fantasy/delivery.sql) · version 4 de `fantasy.operation_version`
6. [Interface de la draft](../fonctions/fantasy/draft_platform.sql) · version 5. Les drafts existantes restent sur Discord et la migration ne modifie aucun choix.

La version 3 complète les postes et championnats manquants sans écraser les choix déjà renseignés. Elle privilégie le poste d’origine du titulaire et utilise le poste connu du joueur pour un remplaçant sans poste enregistré. Pour retrouver le championnat, elle consulte l’historique des équipes à la date du choix. Si cette date manque, elle utilise la première composition issue de la draft ou, à défaut, le début de la draft. Si le championnat reste introuvable au calcul des scores, le bot indique le joueur dont il faut vérifier l’historique.

La version 4 conserve les confirmations existantes. Dans `fantasy.notice`, le bot enregistre le nombre de tentatives, la date et la catégorie du dernier échec. Il renseigne `delivered_at` uniquement après confirmation par Discord. Un blocage de permissions (`forbidden`) ou une destination introuvable (`unavailable`) laisse le message en attente jusqu’à `expires_at`. Vérifie les droits du salon ou les réglages des messages privés. Chaque tentative réserve la notification deux minutes. Si Discord a accepté un message juste avant une interruption, le bot réutilise le même identifiant lors de la reprise pour limiter les doublons pendant la fenêtre de déduplication de Discord.

| Travail | Fréquence | Protection |
| --- | --- | --- |
| Calendrier | 30 min | Import des séries 2027 avec heure publiée, conservation des données déjà reçues en cas de réponse partielle |
| Résultats | 15 min | Jusqu’à cinq séries en attente par passage, reprise des manches absentes, identifiant de manche unique |
| Effectifs | 12 h | Import groupé, minimum de 16 équipes LFL, 10 LEC, 8 LCS et les cinq rôles par équipe |

Les trois imports sont vérifiés au démarrage puis toutes les 15 minutes. Les tentatives et erreurs figurent dans `fantasy.sync_job`. La fraîcheur du calendrier est suivie séparément pour chaque championnat dans `fantasy.schedule_coverage`. Si Leaguepedia est indisponible ou omet un championnat, le bot consulte [le calendrier LoL Esports](https://lolesports.com/en-US/schedule) pour les horaires de secours. La validation des journées attend le retour de la source principale.

Au retour de Leaguepedia, le bot rapproche les séries de secours par championnat et par paire d’équipes. Il reconnaît un report sur une autre semaine si l’affiche est unique dans le même split chez les deux sources. Il retire le doublon en conservant la première échéance enregistrée. Une réponse partielle conserve les autres affiches de secours. La supervision quotidienne signale les séries sans correspondance plus de 12 h après leur horaire si Leaguepedia couvre à nouveau cette période. La prochaine échéance affichée ignore les semaines sans série active.

Les statistiques proviennent des feuilles de match Leaguepedia associées aux données Riot V5. Une page V5 manquante ou invalide laisse la manche en attente. Le bot consigne le motif dans `fantasy.result_issue`, enregistre les autres manches valides et réessaie lors des passages suivants. Une fois la manche importée, le bot efface le signalement correspondant. Les points provisoires sont recalculés à la consultation. Les résultats validés sont relus depuis `fantasy.round_report`.

- `/fantasy_db_status` vérifie les colonnes, les volumes et la dernière synchronisation de chaque tâche.
- `/fantasy_update_db` relance les trois tâches, avec un délai de deux minutes entre deux tentatives manuelles.
- Les seuils de disponibilité sont dans [leaguepedia.py](../fonctions/fantasy/providers/leaguepedia.py). Les inscriptions restent ouvertes si les effectifs sont incomplets. Une draft manuelle ou programmée exige un premier succès de la tâche `pool` pour la source `leaguepedia-2027`, même si les effectifs de l’année précédente figurent encore en base. En cas de panne ultérieure, la dernière liste 2027 validée reste utilisable.

## Rattraper une manche manquante

Chaque manche est importée séparément dans la transaction. Un rejet est isolé dans `fantasy.result_issue`. Les autres manches valides sont conservées. Pour une série terminée dont le nombre de manches est connu, l’exploitant disposant de la connexion PostgreSQL peut compléter les données communes à toutes les ligues.

1. Lancer `python -m fonctions.fantasy.manual` pour lister les séries incomplètes et leurs numéros de manches déjà importés.
2. Préparer un JSON UTF-8 d’après la feuille de match vérifiée, avec les clés `series` (identifiant externe), `number` (numéro de manche), `start` (date ISO 8601 avec fuseau), `duration` (secondes) et `teams` (deux objets).
3. Pour chaque équipe, indiquer `id` exactement comme dans la liste des séries, les booléens `won` et `first_blood`, les entiers `barons`, `dragons`, `towers` et un tableau `players` de cinq joueurs. Chaque joueur doit avoir son `id` Leaguepedia exact, `role`, `kills`, `deaths`, `assists`, `cs`, `triple`, `quadra` et `penta`.
4. Exécuter `python -m fonctions.fantasy.manual manche.json --auteur 123456 --motif "Feuille de match vérifiée"` avec son véritable identifiant Discord. Cette première exécution simule puis annule l’écriture. Contrôler les identifiants avant de relancer avec `--confirmer`.

L’import conserve l’auteur et le motif. Une même série et un même numéro de manche ne peuvent pas être comptés deux fois au retour de la source. Pour modifier une statistique déjà présente dans une ligue, utiliser la correction locale dans Discord.

## Tests

`python -m pytest -q tests -k fantasy` permet de sélectionner les tests Fantasy. Les tests d’intégration nécessitent `FANTASY_TEST_DATABASE_URL` vers une base dédiée nommée `fantasy_test` sans schéma `fantasy`. Ils créent puis suppriment uniquement leur schéma de test. Le workflow GitHub Actions fournit PostgreSQL 16 sans connexion au bot ni à Leaguepedia.
