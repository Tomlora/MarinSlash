# Diagnostic et alertes de Marin

La commande `/diagnostic` est réservée aux administrateurs Discord du serveur. La réponse est éphémère. Le bot vérifie la permission **Administrateur** à chaque appel, y compris si Discord a autorisé la commande à d’autres rôles.

| Commande | Effet |
| --- | --- |
| `/diagnostic` | Consulter les suivis et le salon d’alerte actuel. |
| `/diagnostic alertes:true` | Activer les alertes dans le salon textuel courant ou y déplacer celles du serveur. |
| `/diagnostic alertes:false` | Désactiver les alertes sur ce serveur. |

Les alertes sont désactivées par défaut. Choisir un salon réservé à l’équipe de modération. Tous ses lecteurs verront les incidents et les résolutions. Les messages ne contiennent ni pseudo, ni clé, ni contenu de notification privée. Le bot doit pouvoir voir le salon et y écrire. Les alertes Fantasy activées avec `/fantasy_alertes` gardent leur réglage indépendant.

## Lire le rapport

- **PostgreSQL** indique le temps d’une requête simple. En cas d’indisponibilité, vérifier la connexion configurée par `API_SQL` et les droits de la base.
- **LoL et TFT** affichent le dernier contrôle et le dernier succès observés parmi les comptes actifs du serveur. Une vérification réussie sans nouvelle partie compte comme un succès. Les comptes bannis et les modules désactivés sont exclus. Un récap en erreur est déjà inclus dans le total en attente. Le nombre de parties à récupérer porte sur les lots déjà détectés.
- **Leaguepedia et Fantasy** affichent les imports du calendrier, des résultats et des effectifs partagés entre les ligues. Le rapport indique le recours récent au calendrier de secours. Seules les notifications encore livrables du serveur sont comptées.
- **Discord** vérifie les tâches automatiques et les droits du bot dans les salons configurés. Pour les cartes LoL, TFT et le bilan hebdomadaire, vérifier aussi les permissions d’intégrer des liens et de joindre des fichiers.

Les données proviennent des dernières exécutions du bot. La commande ne consomme aucun quota Riot ou Leaguepedia. « Jamais » indique l’absence de mesure depuis la mise en service du suivi.

## Identifier une interruption LoL

L’ancien message « Suivi LoL interrompu pour le compte … (Incident) » masquait la cause. Il ne permet pas de conclure à un dépassement de quota. Les nouveaux journaux indiquent le code, l’opération et le statut HTTP quand ils sont connus. Par exemple, un premier refus temporaire donne ce message.

```text
Nouvelle tentative de lecture LoL après limitation (rate · quota Riot atteint · historique · HTTP 429 · quota=method · pause=9 s)
```

Le suivi et les récaps partagent la cadence applicative de Riot. Marin tient aussi compte de la limite annoncée pour chaque méthode, y compris pour les défis. En cas de [HTTP 429 de Riot](https://developer.riotgames.com/docs/portal#web-apis_rate-limiting), Marin suspend les requêtes suivies pendant le délai `Retry-After` en secondes, puis relance une fois la lecture concernée. Le type de quota apparaît si Riot le fournit (`application`, `method` ou `service`). Un succès à cette seconde tentative évite de reporter le compte.

Si une lecture nécessaire au suivi échoue de nouveau, Marin conserve la dernière partie confirmée et reprend le lot à un prochain passage. Pour une nouvelle limitation, il respecte à la fois la pause Riot et le délai croissant du suivi. Le contrôle automatique passe toutes les cinq minutes. `/diagnostic` affiche immédiatement le nombre de comptes encore en échec pour quota et la première reprise possible. Cette indication disparaît après un contrôle réussi. Les alertes automatiques conservent leur seuil de 15 minutes.

| Code du journal | Vérification |
| --- | --- |
| `rate` | Limite Riot atteinte. Vérifier la fréquence des autres outils qui utilisent la même clé si le problème persiste. |
| `key` | Vérifier la présence de la clé LoL et les droits de l’application Riot (401 ou 403). |
| `riot` | Vérifier l’opération en cause, la validité de la réponse et la disponibilité de Riot (par exemple 503). Un 404 spectateur signifie simplement que le joueur est hors partie. |
| `permission` ou `discord` | Vérifier le salon, les droits ou la livraison Discord. Un 429 Discord concerne Discord. |
| `db` ou `other` | Vérifier PostgreSQL ou le détail du contrôle, notamment une inscription modifiée en cours de suivi. |

Une erreur de mise à jour du rang après synchronisation, de défis facultatifs ou d’alerte spectateur fait l’objet d’un message séparé. Elle ne remet pas en cause un récap déjà livré.

## Déclenchement des alertes

Marin contrôle les serveurs abonnés toutes les cinq minutes. Il avertit le salon dès le premier contrôle qui détecte une tâche arrêtée, une clé Riot absente ou refusée, un problème de droits ou au moins 20 parties à récupérer pour un même jeu. Vérifier `API_LOL` et `API_tft` côté hébergement si Riot refuse la clé.

| Signal persistant | Seuil |
| --- | --- |
| Échec LoL ou TFT, récap ou notification en attente | 15 min |
| Suivi LoL ou TFT sans contrôle hors délai de nouvelle tentative | 20 min |
| Import Fantasy en erreur ou calendrier ou résultats sans contrôle | 2 h |
| Effectifs Fantasy sans contrôle | 24 h |

Avant le premier contrôle d’un suivi, le délai de silence part de l’activation des alertes. Seuls les changements d’incident provoquent un message. Une résolution est annoncée même si d’autres incidents persistent. Après confirmation d’un envoi, le bot regroupe les changements pendant 15 minutes. Un envoi sans confirmation reste à réessayer après cinq minutes.

La table PostgreSQL `marin_monitor` conserve le salon et les incidents annoncés par serveur. Le bot la crée au premier démarrage avec la table de suivi `marin_sync`. Les alertes reprennent au retour de PostgreSQL, du bot et des droits d’envoi. Si le salon d’alerte devient inaccessible, consulter `/diagnostic` puis réactiver les alertes dans un autre salon.
