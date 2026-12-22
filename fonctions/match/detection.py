"""Détections du lobby et objectifs personnels du récap de partie."""
import asyncio
import logging
import re
from collections import Counter, defaultdict
from itertools import combinations

from fonctions.gestion_bdd import lire_bdd_perso, requete_perso_bdd
from .ganks import GamePhase
from .player_profiles import ROLES, ROLE_ORDER, count, ranked_signals
from .recap_fields import LobbyRole
from .records_ui import _champion_icon

log = logging.getLogger(__name__)
SIDES = ("🔵", "🔴")
EMOTE = re.compile(r"<a?:\w+:\d+>")
LINE_WIDTH = 48


def _label(value, limit=16):
    """Les champs Riot et LoLPros ne doivent pas injecter de Markdown ou de ligne."""
    text = " ".join(str(value or "").split())
    if text.lower() in ("nan", "none"):
        return ""
    text = re.sub(r"[<>*_~|`]", "", text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _width(text):
    return len(EMOTE.sub("  ", text).replace("*", "").replace("`", ""))


def _player_block(player, notes):
    """Garder chaque observation sur une ligne courte, sans répéter le pseudo."""
    lines = [player]
    for note in notes:
        candidate = f"{lines[-1]} · {note}"
        if _width(candidate) <= LINE_WIDTH:
            lines[-1] = candidate
        else:
            lines.append(f"↳ {note}")
    return "\n".join(lines)


def _jungle_line(events, side):
    if events is None:
        return ""
    label = ("Jungle alliée", "Jungle ennemie")[side]
    prefix = f"🗺️ {SIDES[side]} {label} : "
    lanes = ("top", "mid", "bot")
    attempts = Counter(event.lane.value for event in events
                       if event.game_phase == GamePhase.EARLY and event.lane.value in lanes)
    if not attempts:
        return prefix + "aucune tentative"
    best = max(attempts.values())
    leaders = [lane.upper() for lane in lanes if attempts[lane] == best]
    total = sum(attempts.values())
    if len(leaders) > 1:
        return prefix + f"**{'/'.join(leaders)}** (**{best}/{total}** par lane)"
    unit = "tentative" if total == 1 else "tentatives"
    detail = f"**{leaders[0]}** (**{best}/{total}** {unit})"
    line = prefix + "appui " + detail
    return line if _width(line) <= LINE_WIDTH else prefix + detail


def _pro_players(accounts):
    if not accounts:
        return {}
    try:
        rows = lire_bdd_perso(
            """SELECT a.compte, a.joueur, p.role, p.team_plug
               FROM data_acc_proplayers a LEFT JOIN data_proplayers p ON a.joueur = p.plug
               WHERE a.region = 'EUW' AND LOWER(a.compte) = ANY(:accounts)""",
            index_col=None, params={"accounts": accounts}
        ).T.to_dict("records")
        return {row["compte"].lower(): row for row in rows}
    except Exception:
        log.warning("Comptes professionnels indisponibles pour ce lobby", exc_info=True)
        return {}


def probable_duos(match):
    """Croiser les historiques de deux alliés, sans requête supplémentaire."""
    if getattr(match, "thisQ", None) != "RANKED":
        return []
    ids = getattr(match, "thisPuuidListe", ())
    raw = getattr(match, "player_profiles_raw", {})
    candidates = []
    for start in (0, 5):
        for a, b in combinations(range(start, min(start + 5, len(ids))), 2):
            if not ids[a] or not ids[b] or ids[a] == ids[b]:
                continue
            first, second = raw.get(ids[a], {}), raw.get(ids[b], {})
            if not first.get("source") or first["source"] != second.get("source"):
                continue
            left, right = first.get("recent_sides", {}), second.get("recent_sides", {})
            common = left.keys() & right.keys()
            if len(common) >= 4 and all(left[k] is not None and left[k] == right[k] for k in common):
                candidates.append((a, b, len(common)))

    # Le matchmaking peut réunir régulièrement plus de deux joueurs à haut elo.
    partners = Counter(i for a, b, _ in candidates for i in (a, b))
    return [(a, b, n) for a, b, n in candidates if partners[a] == partners[b] == 1]


def _games(n):
    return f"{n} partie{'s' if n != 1 else ''}"


def _winrate(notes, stats, games, minimum, icon=""):
    wr = count(stats.get("winrate"))
    if games >= minimum and wr is not None and (wr <= 40 or 70 <= wr <= 100):
        category = "observations_smurf" if wr >= 70 else "observations_mauvais_joueur"
        champion = f" sur {icon}" if icon else ""
        notes[category].append(f"**{wr} %** de victoires{champion} ({_games(games)})")


def _profile_notes(match, pseudo, role, notes, *, check_fill=True):
    # Ces sources n'ont pas de tag. Ne pas les utiliser en cas d'homonymie.
    played = getattr(match, "all_role", {}).get(pseudo, {}).get(role.lower(), {})
    preferred = getattr(match, "role_pref", {}).get(pseudo, {})
    main = ROLES.get(str(preferred.get("main_role")).lower())
    share = count(preferred.get("poids_role"))
    weight = count(played.get("poids"))
    games = count(getattr(match, "role_count", {}).get(pseudo))
    if (check_fill and main and main != role and share is not None and weight is not None
            and weight <= 15 and games is not None and games > 30):
        notes["first_time"].extend(["Autofill probable", f"{share} % en {main.lower()}"])

    streak = getattr(match, "dict_serie", {}).get(pseudo, {})
    n = count(streak.get("count"))
    result = {"Victoire": "victoires", "Défaite": "défaites", "Defaite": "défaites"}.get(streak.get("mot"))
    if n is not None and n >= 5 and result:
        notes["serie_victoire"].append(f"{n} {result} de suite")


def _champion_notes(notes, stats, icon):
    if not isinstance(stats, dict):
        return
    games = count(stats.get("totalMatches"))
    if games is None:
        return
    share = count(stats.get("poids_games"))
    if games <= 5:
        notes["first_time"].extend([f"Débute sur {icon}", f"**{_games(games)}**"])
    elif games >= 20 and share is not None and share > 70:
        notes["otp"].append(f"**OTP** {icon}")
        detail = f"{share} % des parties sur {icon}"
        wr = count(stats.get("winrate"))
        if wr is not None:
            detail += f" · {wr} % de victoires"
        notes["otp"].append(detail)
    else:
        _winrate(notes, stats, games, 15, icon)


def _cs_lead(match, sides):
    if any(len(side) != 1 for side in sides):
        return {}
    minions = getattr(match, "thisMinionListe", ())
    monsters = getattr(match, "thisJungleMonsterKilledListe", ())
    ally, enemy = (side[0] for side in sides)
    if max(ally, enemy) >= min(len(minions), len(monsters)):
        return {}
    a, b = (minions[i] + monsters[i] for i in (ally, enemy))
    if abs(a - b) <= 70:
        return {}
    leader = ally if a > b else enemy
    return {leader: f"**{abs(a - b)} CS d’avance** ({max(a, b)} vs {min(a, b)})"}


def _is_streamer(pro):
    return bool(pro) and str(pro.get("role")).strip().casefold() == "streamer"


def _player_notes(match, pro, role, pseudo, champion, overall, icon, lead, signals):
    notes = defaultdict(list)
    if pro:
        label = "TWITCH" if _is_streamer(pro) else "PRO"
        notes["observations_proplayers"].append(f"`{label}` **{_label(pro['joueur'])}**")
        job, team = _label(pro["role"], 12), _label(pro["team_plug"], 22)
        detail = team if label == "TWITCH" else (f"{job} chez {team}" if team else job)
        if detail:
            notes["observations_proplayers"].append(detail.strip())
    for kind, detail in signals.items():
        category = {"otp": "otp", "first": "first_time", "fill": "first_time", "smurf": "observations_smurf"}[kind]
        notes[category].append(detail)
        if kind == "otp" and isinstance(champion, dict) and count(champion.get("winrate")) is not None:
            notes[category].append(f"{champion['winrate']} % de victoires")
    if "otp" not in signals and "first" not in signals:
        _champion_notes(notes, champion, icon)
    if "smurf" not in signals and isinstance(overall, dict):
        _winrate(notes, overall, count(overall.get("nbgames")) or 0, 20)
    if pseudo:
        _profile_notes(match, pseudo, role, notes, check_fill="fill" not in signals)
    if lead:
        notes["ecart_cs_txt"].append(lead)
    return notes


def _ordered_notes(notes):
    # Le détail de l'OTP vient après la série pour laisser les deux sur la même ligne.
    for category, items in notes.items():
        yield from items[:1] if category == "otp" else items
    yield from notes.get("otp", [])[1:]


class DetectionMixin:
    """Mixin pour la détection de patterns joueurs."""

    async def get_lobby_analysis(self) -> list[LobbyRole]:
        """Parcourir les joueurs dans l'ordre du match, jamais dans l'ordre des réponses API."""
        names = self.thisRiotIdListe
        duplicates = Counter(name.lower() for name in names)
        displays = [_label(name) + ("#" + _label(tag, 5) if duplicates[name.lower()] > 1 else "")
                    for name, tag in zip(names, self.thisRiotTagListe)]
        accounts = [f"{name}#{tag}".lower() for name, tag in zip(names, self.thisRiotTagListe)]
        pros = await asyncio.to_thread(_pro_players, accounts)
        # Conserver l'ordre des lignes de l'image avant le regroupement par rôle.
        self.pro_teams = {
            i: pros[account]["team_plug"] for i, account in enumerate(accounts) if account in pros
        }
        self.streamers = {i for i, account in enumerate(accounts) if _is_streamer(pros.get(account))}
        overall = {key.lower(): value for key, value in getattr(self, "winrate_joueur", {}).items()}
        champions = {key.lower(): value for key, value in getattr(self, "winrate_champ_joueur", {}).items()}
        icons = [_champion_icon(name) for name in self.thisChampNameListe]

        # Les cinq premiers indices correspondent toujours à l'équipe suivie.
        by_role = {role: ([], []) for role in ROLE_ORDER}
        for i, position in enumerate(self.thisPositionListe):
            role = ROLES.get(str(position).lower(), "AUTRE")
            side = 0 if i < 5 else 1
            by_role.setdefault(role, ([], []))[side].append(i)

        observations = defaultdict(list)
        self.profile_badges = {}
        self.duo_badges = {}
        result = []
        pairs = []
        for number, (a, b, games) in enumerate(probable_duos(self), 1):
            self.duo_badges[a] = self.duo_badges[b] = number
            pairs.append(_player_block(f"{SIDES[a // 5]} `{number}` **{displays[a]} + {displays[b]}**",
                                       [f"{_games(games)} ensemble"]))
        if pairs:
            result.append(LobbyRole("`DUOS PROBABLES` · 10 parties précédentes", pairs))
        for role, sides in by_role.items():
            header = f"`{role}`"
            if role in ROLE_ORDER and all(len(side) == 1 for side in sides):
                header += "  " + " vs ".join(icons[side[0]] or "❔" for side in sides)
            jungle = ""
            if role == "JUNGLE":
                lines = [_jungle_line(getattr(self, attr, None), side)
                         for side, attr in enumerate(("ally_ganks", "enemy_ganks"))]
                jungle = "\n".join(filter(None, lines))

            players = []
            lead = _cs_lead(self, sides) if role in ROLE_ORDER else {}
            for side, indices in enumerate(sides):
                for i in indices:
                    key = accounts[i]
                    pseudo = names[i].lower()
                    player = f"{SIDES[side]} **{displays[i]}**"
                    tracked = i == self.thisId % 5
                    signals = ranked_signals(self, i, role)
                    if signals:
                        self.profile_badges[i] = next(iter(signals))
                    notes = _player_notes(
                        self, pros.get(key), role, pseudo if duplicates[pseudo] == 1 else None,
                        None if tracked else champions.get(key), None if tracked else overall.get(key),
                        icons[i] or "❔", lead.get(i), signals,
                    )
                    if notes:
                        for category, items in notes.items():
                            observations[category].append(_player_block(player, items))
                        players.append(_player_block(player, _ordered_notes(notes)))

            if players or jungle:
                result.append(LobbyRole(header, players, jungle))

        # Conserver les catégories historiques de get_observations().
        for attr in ("observations_proplayers", "observations_smurf", "observations_mauvais_joueur",
                     "first_time", "otp", "serie_victoire", "ecart_cs_txt"):
            setattr(self, attr, "\n".join(observations[attr]))
        return result

    async def detection_gap(self):
        """Détecte les gaps significatifs entre joueurs."""
        self.txt_gap = ''

        if hasattr(self, 'df_data_match'):
            roles = ['TOP', 'JGL', 'MID', 'ADC', 'SUPP']
            self.ecarts_gap = {}
            self.emote_gap = {}
            self.max_ecart_role = None
            self.max_ecart_valeur = 0

            if not self.df_data_match.empty:
                for i in range(5):
                    joueur = self.thisRiotIdListe[i].lower()
                    adversaire = self.thisRiotIdListe[i + 5].lower()

                    points_joueur = self.dict_serie[joueur]['points']
                    points_adversaire = self.dict_serie[adversaire]['points']

                    ecart = points_joueur - points_adversaire
                    ecart = 0 if points_joueur == 0 or points_adversaire == 0 else ecart
                    role = roles[i]
                    self.emote_gap[role] = ':green_circle:' if ecart > 0 else ':red_circle:'
                    self.ecarts_gap[role] = abs(ecart)

            for key, value in self.ecarts_gap.items():
                if value > 20:
                    emote = self.emote_gap[key]
                    self.txt_gap += f'{emote}**{key}** GAP | '


class ObjectifsMixin:
    """Mixin pour la gestion des objectifs personnels."""

    async def traitement_objectif(self):
        """Traite les objectifs personnels du joueur."""
        objectifs_en_attente = lire_bdd_perso(
            f'''SELECT * FROM objectifs_lol_suivi
            WHERE id_compte = {self.id_compte}
            AND match_id IS NULL''',
            index_col=None
        ).transpose()

        for _, obj in objectifs_en_attente.iterrows():
            objectif_id = obj['objectif_id']
            valeur_attendue = obj['valeur_attendue']

            # Check si déjà existant
            check = lire_bdd_perso(
                f'''SELECT 1 FROM objectifs_lol_suivi
                WHERE id_compte = {self.id_compte}
                AND match_id = '{self.last_match}'
                AND objectif_id = {objectif_id}
                LIMIT 1''',
                index_col=None
            )
            if not check.empty:
                continue

            # Évaluation selon le type d'objectif
            if objectif_id == 1:  # CS/min
                valeur_obtenue = self.thisMinionPerMin
                atteint = valeur_obtenue >= valeur_attendue
            elif objectif_id == 2:  # KP%
                valeur_obtenue = self.thisKP
                atteint = valeur_obtenue >= valeur_attendue
            elif objectif_id == 3:  # KDA
                valeur_obtenue = self.thisKDA if self.thisDeaths != 0 else self.thisKills + self.thisAssists
                atteint = valeur_obtenue >= valeur_attendue
            elif objectif_id == 4:  # Deaths max
                valeur_obtenue = self.thisDeaths
                atteint = valeur_obtenue <= valeur_attendue
            else:
                valeur_obtenue = 0
                atteint = False

            requete_perso_bdd(
                """INSERT INTO objectifs_lol_suivi
                (id_compte, match_id, objectif_id, valeur_attendue, valeur_obtenue, atteint, date_partie)
                VALUES
                (:id_compte, :match_id, :objectif_id, :valeur_attendue, :valeur_obtenue, :atteint, NOW())""",
                {
                    'id_compte': self.id_compte,
                    'match_id': self.last_match,
                    'objectif_id': objectif_id,
                    'valeur_attendue': valeur_attendue,
                    'valeur_obtenue': valeur_obtenue,
                    'atteint': atteint,
                }
            )

    async def show_objectifs(self):
        """Affiche les objectifs du joueur pour ce match."""
        objectifs = lire_bdd_perso(
            f'''SELECT suiv.*, types.nom, types.description
            FROM objectifs_lol_suivi suiv
            JOIN objectifs_lol_types types ON suiv.objectif_id = types.id
            WHERE suiv.id_compte = {self.id_compte}
            AND suiv.match_id = '{self.last_match}' ''',
            index_col=None
        ).transpose()

        if not objectifs.empty:
            txt = ''
            description = "🎯 Objectifs personnels :\n"
            for _, data in objectifs.iterrows():
                etat = "✅" if data['atteint'] else "❌"
                txt += f"- {etat} {data['description']} ({data['valeur_attendue']}): {round(data['valeur_obtenue'], 2)}\n"

            return description, txt
        return None, None
