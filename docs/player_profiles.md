# Caractéristiques des dix joueurs

Cette version intègre la carte de la PR #53 et teste les deux fonctionnalités
ensemble. Ordre de fusion validé : **PR #53 avec « Create a merge commit », puis
PR #54**. Un squash/rebase de la PR #53 réécrit l'historique : mettre alors la PR
#54 à jour sur le nouveau master avant de la fusionner. Les deux boutons
coexistent avec Records, Teamfight, Ganks, Score, Or et Challenges sur deux lignes
(cinq boutons puis trois quand tout est présent). Les snapshots `data.map` et
`data.players` sont écrits ensemble dans la même ligne JSONB ; un test vérifie
leur conservation lors d'une réanalyse.

Le bouton **Caractéristiques des joueurs** du récap ouvre une réponse privée.
Les onglets **Alliés** et **Adversaires** présentent cinq joueurs chacun, par
rôle. Le PUUID et le `teamId` Riot du compte suivi déterminent le camp allié,
y compris lorsque ce compte joue côté rouge.

L’onglet **Face-à-face** compare les champions joués au même poste. La flèche
▶ indique le duel du compte suivi. Chaque ligne affiche le Riot ID, le rang
Solo/Duo et le taux de victoire sur le champion avec le nombre de parties,
quand ces données sont disponibles. Les écarts d’or, de CS (jungle comprise)
et de dégâts aux champions correspondent aux totaux de fin de partie de
l’allié moins ceux de son adversaire. Un écart positif indique une avance alliée.

Un duel nécessite un seul joueur à ce poste dans chaque camp et au moins un
écart calculable. Une statistique manquante d’un côté masque uniquement cet
écart. Les anciens récaps sans ces totaux conservent les deux onglets d’équipe.
Le rang et les totaux proviennent des données Riot déjà reçues et sont conservés
dans `data.players` avec les profils.

Chaque fiche contient le nom et tag, l'emote du champion (ou son nom si l'emote
manque), le winrate global Solo/Duo et ses victoires/défaites, le même bilan sur le
champion joué, le rôle principal et sa proportion, le rôle joué, le statut OTP et
l'autofill probable avec la fréquence du rôle joué. Les dix joueurs sont inclus,
y compris le compte suivi et les petits historiques. Aucun seuil de bon/mauvais
winrate ne masque les fiches.

Les labels OTP/autofill conservent les heuristiques des insights : au moins 20
parties sur le champion et part entière >70 % pour OTP ; fréquence du rôle joué
≤15 % et historique de plus de 30 parties pour l'autofill (estimation, pas une
confirmation du matchmaking). Les valeurs de fréquence restent visibles même
quand ces seuils ne sont pas atteints. Les insights publics ne sont pas modifiés.

## Acquisition et conservation

`external_data.py` capture les valeurs avant les filtres de présentation :

- Mobalytics : comptes `wins/losses` de `RANKED_SOLO`, statistiques champion avant
  le seuil de 30 parties et les valeurs de repli, historique de rôles déjà reçu.
- U.GG : comptes exacts du classement Solo/Duo, historique champion déjà chargé,
  rôles récents déjà reçus. Le rang est réinitialisé à chaque joueur pour éviter
  qu'une réponse absente réutilise celui du joueur précédent.

Les lignes d'un même champion sont additionnées (par rôle chez Mobalytics). Une
défaite peut être calculée par `totalMatches - wins` ; aucun compte n'est déduit
d'un pourcentage arrondi. Un historique valide sans le champion joué donne
0 V / 0 D, alors qu'un profil absent reste explicitement indisponible. Les noms
identiques avec des tags différents sont distingués par le PUUID.

Le snapshot versionné est enregistré dans `match_recap_details.data.players`,
avec les autres détails du récap. Il persiste après redémarrage et n'est pas
recalculé au clic. Les anciens récaps sans snapshot affichent une explication.
La table JSONB existante suffit, sans migration supplémentaire.

Aucune collecte n'est activée et aucun appel Riot, U.GG ou Mobalytics n'est ajouté.
Les données dépendent donc des fournisseurs et de la collecte existante. Les
périodes couvertes par le classement, les champions et les rôles peuvent différer
(notamment les rôles récents U.GG).

La vue utilise l'acquittement privé et le chargement en thread des vues de match
existantes. Les tests couvrent les vrais chemins d'acquisition avec APIs simulées,
les comptes exacts, les faibles échantillons, les joueurs manquants, la persistance
PostgreSQL, l'ordre des équipes et les composants interactions.py 5.13.2.
