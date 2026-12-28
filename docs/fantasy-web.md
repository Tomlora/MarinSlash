# Marin Fantasy sur le web

Chaque manager utilise son compte Discord. Les ligues, les joueurs, les échanges, les scores et les verrouillages sont communs au site et aux [commandes Fantasy](fantasy-2027.md). Une ligue peut compter quatre managers sur chaque interface. Tu peux aussi passer de l’une à l’autre au fil de la semaine.

## Jouer

1. Connecte-toi avec Discord, sélectionne le serveur et ouvre ta ligue. Pour rejoindre une ligue privée, indique son numéro et son code. Le propriétaire reçoit le code une fois à la création et peut le renouveler dans **Gestion**.
2. Avant la draft, le propriétaire choisit le salon des annonces dans **Gestion**. Pour une ligue privée, réserve ce salon aux participants. Sans salon, les tours ne sont pas annoncés sur Discord. Les messages privés pour les offres d’échange sont indépendants du salon.
3. Dans **Draft**, choisis tes favoris. Le propriétaire décide entre **Site web** et **Discord** en programmant ou en lançant la draft. Pour modifier ce choix avant le lancement, modifie ou retire la programmation. Pendant la draft, les sélections manuelles sont réservées à l’interface choisie. Le tableau reste consultable des deux côtés. Le chronomètre du bot fait foi et les choix automatiques restent actifs. En cas de panne, le propriétaire peut suspendre la draft avec `/fantasy gestion draft`.
4. Après le dernier choix, consulte **Effectif** pour titulariser un remplaçant, étudier la composition suggérée ou regarder un adversaire. Quand la journée est verrouillée, prépare le plan de la semaine suivante. Dans **Marché**, choisis qui libérer avant de confirmer le recrutement.
5. Dans **Échanges**, sélectionne un manager et les deux joueurs ou équipes. **Simuler** reste privé. **Envoyer l’offre** enregistre la proposition et Marin tente de prévenir le destinataire par MP. Il peut répondre sur le site ou avec `/fantasy echange accepter` ou `refuser`. Si les MP sont fermés, l’offre apparaît quand même dans les deux interfaces. Actualise la page pour voir la décision.
6. Retrouve le calendrier, compare les joueurs et consulte le classement. **Bilans** regroupe les analyses de la journée, la forme, les duels, les simulations, les archives et les journaux. **Notifications** ouvre ta boîte privée. **Gestion** permet de gérer les managers, les invitations, les corrections et les saisons.

Les commandes d’administration du serveur Discord, la supervision et les imports de données restent dans Marin.

## Essayer la démo sur le PC

Depuis la racine du dépôt, avec l’environnement Python du bot et les dépendances installées, exécute `python -m fantasy_web`, puis ouvre [la démo locale](http://127.0.0.1:8787/demo). Le calcul utilise un effectif fictif de 2 à 8 managers sur 1 à 52 journées. Aucun compte, connexion PostgreSQL ou envoi Discord n’est nécessaire. Arrête la démo avec Ctrl+C avant d’utiliser ce même port avec Marin. Une fois le site complet lancé, la page `/demo` reste disponible.

## Activer le site complet sur le serveur

Le site est une extension facultative de Marin. Il utilise Python, aiohttp et des modèles Jinja. Les opérations de jeu appellent les mêmes services PostgreSQL que Discord. Tant que `FANTASY_WEB_URL` est absente, le bot fonctionne sans ouvrir de port web.

1. Déploie la branche complète, y compris `cogs/fantasy_web.py`, le dossier `fantasy_web` et les migrations SQL. Dans l’environnement du bot, installe la dépendance supplémentaire avec `python -m pip install "Jinja2>=3.1.6,<4"`. Conserve la connexion `API_SQL` habituelle. Sur une base vide seulement, suis [l’installation Fantasy](fantasy-2027.md#exploitation).
2. Réserve un nom HTTPS au site, par exemple `https://fantasy.example.org`. Sur le PC serveur, dirige uniquement ce nom vers `http://127.0.0.1:8787` avec ton proxy HTTPS. Conserve l’origine des formulaires et évite de journaliser la chaîne de requête de la route OAuth. L’écoute de Marin reste locale. Le port du Dashboard SW, `8501`, est réservé et les paramètres Streamlit ne sont pas lus.
3. Dans le [portail Discord](https://discord.com/developers/applications), ouvre l’application de Marin et ajoute dans **OAuth2 → Redirects** l’adresse publique suivie de `/connexion/discord`, par exemple `https://fantasy.example.org/connexion/discord`. Le site utilise [le flux OAuth2 avec code](https://docs.discord.com/developers/topics/oauth2) et demande uniquement `identify`. Marin vérifie que le compte appartient au serveur autorisé.
4. Configure les variables du processus de Marin. Conserve le secret OAuth dans les paramètres privés de l’hébergement. Le jeton du bot et le secret OAuth ont des rôles distincts.

| Variable | Valeur |
| --- | --- |
| `FANTASY_WEB_URL` | Origine publique HTTPS sans chemin. Pour un essai sur la même machine, `http://127.0.0.1:8787` avec la redirection Discord correspondante. |
| `FANTASY_WEB_GUILDS` | Identifiants numériques des serveurs Discord autorisés, séparés par des virgules. Marin doit y être présent. |
| `FANTASY_WEB_CLIENT_ID` | ID de l’application Discord. Par défaut, Marin reprend `bot_marin`. |
| `FANTASY_WEB_CLIENT_SECRET` | Secret client OAuth2 de cette application. |
| `FANTASY_WEB_PORT` | Facultatif, `8787` par défaut. Si le port est occupé, choisis une valeur libre et adapte le proxy. |

5. Redémarre Marin. Vérifie le message `Site Fantasy disponible sur 127.0.0.1, port 8787`, puis teste la connexion avec un membre autorisé. La migration [version 5](../fonctions/fantasy/draft_platform.sql) ajoute `fantasy.league.draft_platform`. Les drafts existantes restent sur Discord. Si le rôle PostgreSQL ne peut pas modifier le schéma, applique les migrations dans l’ordre indiqué dans la documentation Fantasy.
6. Crée une ligue de contrôle, configure son salon et vérifie l’accès avec un second compte. En semaine ouverte, propose un échange depuis le site et réponds dans Discord. Actualise **Effectif** et vérifie l’historique des deux côtés.

Les sessions durent huit heures au maximum et sont conservées en mémoire dans le processus du bot. Un redémarrage demande une nouvelle connexion. Lors d’un déploiement, exécute une seule instance web pour cette origine. En cas de conflit de port, le site signale l’erreur et le bot poursuit ses commandes Discord. Pour désactiver le site, termine ou suspends d’abord les drafts web et retire leurs programmations, puis supprime `FANTASY_WEB_URL` et redémarre Marin.

## Si un formulaire est refusé

Cherche `Fantasy · POST` dans les avertissements de Marin. Le journal indique la route et le motif du refus sans enregistrer le contenu du formulaire.

- **Origine nulle** — Actualise la page. Vérifie que le proxy conserve `Referrer-Policy: same-origin` sur les pages du site. Les redirections OAuth conservent `no-referrer`.
- **Origine différente** — Vérifie que l’adresse utilisée dans le navigateur correspond à `FANTASY_WEB_URL`, protocole et port compris.
- **Session absente ou expirée** — Reconnecte-toi avec Discord, notamment après un redémarrage de Marin.
- **Jeton CSRF absent ou invalide** — Recharge le formulaire avant de réessayer, surtout après une reconnexion dans un autre onglet.

## Tests

Avec les dépendances du [workflow](../.github/workflows/test-fantasy.yml), lance `python -m pytest -q tests/test_fantasy_web.py tests/test_fantasy_mixed.py tests/test_fantasy_draft_platform.py`. Les tests PostgreSQL attendent une base dédiée nommée `fantasy_test` dans `FANTASY_TEST_DATABASE_URL`. Le scénario mixte couvre les 72 choix de huit managers, les quatre échanges croisés, leur mise en file pour Discord et les changements de titulaires.
