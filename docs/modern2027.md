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

## Vérification

Depuis la racine du dépôt, exécuter `python -m pytest -q tests/test_image_modern2027.py`.
Le test de migration utilise une table temporaire sur la base de test
`TEST_POSTGRES_DSN` en CI. Les autres tests fonctionnent hors ligne.
