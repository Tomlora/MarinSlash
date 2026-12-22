# Déjà croisés en RANKED

Le nombre sur le bouton correspond aux **joueurs distincts du lobby** déjà
croisés par le compte suivi, alliés et adversaires confondus. Quand aucun
joueur n'est reconnu, le bouton reste absent. L'image du match reste intacte.

![Exemple fictif du bouton Discord et du bilan privé de Nova](ranked_rencontres.png)

Le clic affiche une réponse visible uniquement par la personne qui clique.
Les résultats sont ceux du compte suivi sur le récap. S'il y a plusieurs
joueurs, un menu les propose par nombre de rencontres décroissant, puis
par date de dernière rencontre. Avec un seul joueur, le bilan s'ouvre directement.

## Périmètre de l'historique

- Seules les parties RANKED enregistrées pour ce compte avant le match
  affiché sont éligibles, toutes saisons confondues. Un identifiant de partie
  compte une fois, même en présence de plusieurs combats ou comptes suivis.
- Le bot retrouve les joueurs par leur identifiant Riot stable (PUUID)
  dans les données de combat du compte suivi. Sur les anciennes feuilles
  sans cette information, il exige les deux Riot ID complets, tag inclus,
  et compare leurs camps sur la même feuille. Le bilan signale ces rapprochements.
  Un changement ou une réattribution du Riot ID peut affecter ces anciennes parties.
- La sauvegarde du récap conserve le bilan dans `match_recap_details`, sans
  migration ni appel à Riot. Recharger ce récap conserve le même historique.
  Les récapitulatifs enregistrés avant cette évolution restent sans bouton
  tant qu'ils n'ont pas été recalculés.
