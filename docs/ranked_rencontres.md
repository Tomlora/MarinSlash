# Déjà croisés en RANKED

Le nombre sur le bouton correspond aux **joueurs distincts du lobby** déjà
croisés par le compte suivi, alliés et adversaires confondus. Quand aucun
joueur n'est reconnu, le bouton reste absent. L'image du match reste intacte.

![Exemple fictif du bouton Discord et du bilan privé de Nova](ranked_rencontres.png)

Le clic affiche une réponse visible uniquement par la personne qui clique.
Les résultats sont ceux du compte suivi sur le récap. S'il y a plusieurs
joueurs, un menu les propose par nombre de rencontres décroissant, puis
par date de dernière rencontre. Avec un seul joueur, le bilan s'ouvre directement.

## Retrouver une partie sur LeagueOfGraphs

Sous le bilan, chaque ligne indique la date et l'heure locales, le résultat
du compte suivi et si les deux joueurs étaient alliés ou adversaires.
**Voir ↗** ouvre la partie EUW sur LeagueOfGraphs. Le lien sélectionne le
compte suivi quand son numéro de participant est connu pour cette partie.

Les rencontres apparaissent de la plus récente à la plus ancienne, cinq par
page. **Précédent** et **Suivant** conservent le joueur sélectionné. Choisir
un autre joueur ramène à sa première page.

![Exemple fictif avec sept rencontres sur deux pages](rencontres_leagueofgraphs.png)

## Périmètre de l'historique

- Seules les parties RANKED enregistrées pour ce compte avant le match
  affiché sont éligibles, toutes saisons confondues. Un identifiant de partie
  compte une fois, même en présence de plusieurs combats ou comptes suivis.
- Le bot retrouve les joueurs par leur identifiant Riot stable (PUUID)
  dans les données de combat du compte suivi. Sur les anciennes feuilles
  sans cette information, il exige les deux Riot ID complets, tag inclus,
  et compare leurs camps sur la même feuille. Le bilan signale ces rapprochements.
  Un changement ou une réattribution du Riot ID peut affecter ces anciennes parties.
- Le bot enregistre le bilan et les parties qui le composent dans
  `match_recap_details` avec la même requête d'historique, sans migration
  ni appel supplémentaire à Riot. Il construit les liens localement.
- Un ancien récap qui ne conserve que les totaux reste consultable avec
  la mention « Liste indisponible pour cet ancien récap ». Un recalcul du
  récap permet d'enregistrer les parties. Les récaps antérieurs à l'ajout
  du bouton restent sans bouton jusqu'à leur recalcul.
