# Changer de saison LoL

La commande `/modifier_settings league_nouvelle_saison` affecte tous les serveurs.
Seul le propriétaire de l’application Discord peut l’exécuter depuis un serveur.
Le groupe de commandes reste réservé par défaut aux membres qui gèrent le serveur.

## Déploiement

Déployer le code et exécuter une fois [la migration de stats_vs_champ](../scripts/update_stats_vs_champ_season.sql)
avec le propriétaire de la vue. Elle conserve les filtres locaux et remplace le numéro de
saison fixe par une lecture de `settings`. Elle ne change pas la saison en cours.
Si la vue est absente ou si son filtre a changé de forme, vérifier sa définition avant
de l’adapter. Le script ne crée pas de vue avec des filtres inventés.

## Jour de la transition

1. Attendre la fin du suivi des dernières parties de l’ancienne saison. Les nouvelles parties
   sont associées à la saison active au moment de leur traitement.
2. Vérifier les valeurs avec la requête ci-dessous et confirmer le nouvel identifiant
   de saison auprès de U.GG. Le bot vérifie que cet entier augmente sans en déduire la valeur.
3. Renseigner les trois options. Pour la S16 au split 1, utiliser `table_source=suivi_s16`,
   `table_copy=suivi_s16_1` et le nouvel identifiant dans `season_ugg`.
4. Attendre la confirmation privée. La commande laisse finir les traitements en cours.
   Vérifier ensuite que `saison` vaut `17`, `last_season` vaut `16_1` et `split` vaut `1`.
   Les commandes utilisent la nouvelle saison sans redémarrage.

```sql
SELECT parametres, value
FROM settings
WHERE parametres IN ('saison', 'split', 'last_season', 'season_ugg');
```

Le classement précédent reste dans `suivi_s16_1` et `ranked_aram_s16`.
Les compteurs des deux classements S17 repartent à zéro avec les mêmes comptes
et leurs activations ARAM. Les historiques de matchs restent intacts.
En cas de conflit, vérifier les tables et les paramètres avant toute nouvelle tentative.
Une seconde demande avec les mêmes options ne peut pas avancer d’une saison supplémentaire.
