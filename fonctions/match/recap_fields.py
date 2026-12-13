"""Champs du récap public. Les blocs de joueurs restent attachés à leur rôle."""
from dataclasses import dataclass

FIELD_LIMIT = 1024
EMBED_LIMIT = 6000
FIELD_COUNT = 25
LOBBY_TITLE = "🔍 Analyse lobby"


@dataclass
class LobbyRole:
    header: str
    players: list[str]
    jungle: str = ""


def _size(text):
    # Le code des emotes et le Markdown comptent aussi, même s'ils sont invisibles.
    return len(text.encode("utf-16-le")) // 2


def _pack(items, separator="\n", prefix=""):
    """Découper entre deux éléments complets, en répétant l'en-tête si besoin."""
    current = ""
    for item in items:
        if _size(prefix + item) > FIELD_LIMIT:
            item = "…"
        if current and _size(prefix + current + separator + item) > FIELD_LIMIT:
            yield prefix + current
            current = ""
        current = current + separator + item if current else item
    if current:
        yield prefix + current


def _lobby_chunks(roles, player_limit=None):
    blocks = []
    for role in roles:
        players = role.players[:player_limit]
        if player_limit is not None:
            player_limit -= len(players)
            players = [_first_observation(player) for player in players]
        if role.jungle:
            players.append(role.jungle)
        blocks.extend(_pack(players, prefix=role.header + "\n"))
    return _pack(blocks, separator="\n\n")


def _first_observation(player):
    first, _, rest = player.partition("\n")
    if " · " not in first and rest:
        return first + "\n" + rest.splitlines()[0]
    return first


def _fields(title, chunks, budget, slots):
    """Réserver le titre de chaque suite et ne jamais tronquer une emote."""
    fields = []
    for i, value in enumerate(chunks, 1):
        name = title if i == 1 else f"{title} ({i})"
        available = budget - _size(name)
        if len(fields) >= slots or _size(value) > available:
            break
        fields.append((name, value))
        budget = available - _size(value)
    return fields, budget, slots - len(fields)


def _insight_lines(text, roles):
    """L'ancien récap peut réunir les deux appuis sur une seule ligne d'Insights."""
    marker = "🗺️ "
    shown = tuple(
        line.removeprefix(marker).partition(" : ")[0] + " : appui "
        for role in roles for line in role.jungle.splitlines()
    )
    for line in text.splitlines():
        if not shown or not line.startswith(marker):
            yield line
            continue
        parts = line.removeprefix(marker).split(" · ")
        remaining = [part for part in parts if not part.startswith(shown)]
        if remaining:
            yield marker + " · ".join(remaining)


def add_recap_analysis(embed, objectives, roles, insights, insights2=""):
    """Réserver les records, objectifs et Insights avant d'insérer le lobby."""
    data = embed.to_dict()
    existing = data.get("fields", [])
    used = [data.get("title", ""), data.get("description", ""),
            data.get("author", {}).get("name", ""), data.get("footer", {}).get("text", "")]
    used.extend(field[key] for field in existing for key in ("name", "value"))
    budget = EMBED_LIMIT - sum(_size(text) for text in used)
    slots = FIELD_COUNT - len(existing)

    # Préserver les deux lignes jungle ensemble, même avec beaucoup d'Insights.
    minimum, budget, slots = _fields(LOBBY_TITLE, _lobby_chunks(roles, 0), budget, slots)

    goals = []
    title, text = objectives
    if title and text:
        lines = [line.removeprefix("- ").strip() for line in text.splitlines() if line.strip()]
        goals, budget, slots = _fields(title.strip(), _pack(lines, " · "), budget, slots)

    # L'ancien module d'appui peut couper au milieu d'une ligne à 1 000 caractères.
    lines = _insight_lines((insights + insights2).strip(), roles if minimum else ())
    highlights, budget, slots = _fields("Insights", _pack(lines), budget, slots)
    budget += sum(_size(name) + _size(value) for name, value in minimum)
    slots += len(minimum)

    # Essayer toutes les observations, puis une par joueur, enfin des blocs entiers.
    count = sum(len(role.players) for role in roles)
    lobby = minimum
    for keep in (None, *range(count, 0, -1)):
        chunks = list(_lobby_chunks(roles, keep))
        title = LOBBY_TITLE if keep is None else LOBBY_TITLE + " · résumé"
        candidate, _, _ = _fields(title, chunks, budget, slots)
        if len(candidate) == len(chunks):
            lobby = candidate
            break

    for name, value in goals + lobby + highlights:
        embed.add_field(name=name, value=value, inline=False)
