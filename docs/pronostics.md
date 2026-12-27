# Calendrier e-sport et pronostics

## Jouer dans Discord

1. Lance `/competition_lol calendrier` pour afficher les rencontres au serveur, ou `/competition_lol pronostic` pour ouvrir la même vue en privé. Le premier vote suffit pour participer. Tu n’as besoin ni d’un compte Riot suivi ni d’une ligue Fantasy.
2. Clique sur l’équipe qui gagnera la série. La confirmation est privée. Pour changer de choix avant la clôture, clique sur l’autre équipe.
3. Retrouve tes pronostics avec `/competition_lol mes_votes`. Une série en attente de résultat ne fait pas encore partie du classement.
4. Consulte `/competition_lol classement`. Le serveur voit les points, le nombre de séries comptabilisées et le taux de réussite. Les choix individuels restent privés.

Les quatre commandes acceptent `ligue` (LFL, LEC, LCS, LCK ou LTA) et `page`. Les boutons de navigation ouvrent la nouvelle page en privé sans remplacer le message du salon.

Par défaut, le calendrier montre les rencontres à venir de la prochaine semaine jouée, y compris cette semaine s’il reste des matchs. Ajoute `semaines:0` pour cette semaine ou `semaines:1` pour la suivante. Comme en Fantasy, la semaine commence le lundi à 9 h, heure de Paris. Discord affiche les heures dans ton fuseau.

## Clôture et calcul des points

Les pronostics ferment **série par série**. Le bot vérifie l’heure de PostgreSQL, le statut de la série et les deux équipes au moment du clic. Un report ne repousse pas l’échéance déjà affichée. Un clic sur une ancienne affiche est refusé si ses équipes ont changé. Une rencontre sans deux équipes identifiées, issue du calendrier de secours ou sans actualisation depuis plus de deux heures reste visible avec le vote désactivé.

Le dernier choix valide avant la clôture compte. Pour la LFL, la LEC et les LCS, si l’heure réelle de la première manche arrive tardivement et précède la clôture, le bot reprend le dernier choix antérieur à ce début réel. Les votes passent hors classement si les adversaires changent ou si la série est annulée.

Trouver le vainqueur d’un BO1, BO3 ou BO5 rapporte **un point par série**. Les égalités de points donnent le même rang. Les résultats sont recalculés à la lecture, y compris après correction de la source. Le classement cumule les séries jouées sur le serveur et reste indépendant des points et des estimations de Fantasy.

## Administration

- Au démarrage, le bot installe [le schéma PostgreSQL des pronostics](../scripts/pronostics.sql) dans la base `API_SQL`. Le rôle doit pouvoir créer le schéma et ses tables, ou disposer des droits de lecture et d’écriture sur les tables et d’utilisation des séquences après installation manuelle. L’ancienne table `calendrier_pro_lol` reste intacte. Aucune inscription historique sans serveur identifié n’est reprise.
- La LFL, la LEC et les LCS utilisent directement le calendrier, les équipes et les manches de [Fantasy 2027](fantasy-2027.md). Les points attendent toutes les manches annoncées et un vainqueur identifiable. Les séries de secours restent consultables jusqu’à confirmation par Leaguepedia.
- Le bot importe les séries LCK et LTA depuis Leaguepedia au démarrage puis toutes les 30 minutes. La fenêtre couvre les 60 derniers jours et les 90 prochains. Le vainqueur publié par Leaguepedia fait foi. Les données existantes sont conservées en cas d’échec de l’import.
- `/config_competition_lol maj` relance les deux calendriers pour les administrateurs. Les résultats Fantasy suivent leur propre cycle d’import. Consulte `/fantasy_db_status` en cas de retard sur ces séries.

## Vérification hors ligne

Les tests de [tests/test_pronostics.py](../tests/test_pronostics.py) utilisent Discord et Leaguepedia simulés. Pour exécuter également les tests SQL, configure `PRONOSTICS_TEST_DATABASE_URL` vers une base PostgreSQL vide nommée `pronostics_test`. Les créations de schémas et les écritures sont annulées après chaque scénario.

```sh
python -m pytest -q tests/test_pronostics.py
```
