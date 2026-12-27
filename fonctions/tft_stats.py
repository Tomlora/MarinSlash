"""Statistiques TFT sur les comptes actifs du serveur, sans nouvel appel Riot."""

from datetime import datetime, timezone
import re

from sqlalchemy import text

from .tft_accounts import accounts


def game_datetime(milliseconds):
    # Ne pas dater les anciens matchs de l'heure du rattrapage.
    try:
        if float(milliseconds) >= 1e12:
            return datetime.fromtimestamp(float(milliseconds) / 1000, tz=timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        pass
    return None


def label(value):
    """Libellé de secours pour les identifiants Riot des unités, objets, traits et augments."""
    value = str(value).rsplit("/", 1)[-1]
    if value.upper().startswith("DA_"):
        # Exemples Riot : DA_19_Ahri, DA_Mosher19, DA_Jazz19_DigOnThis.
        value = re.sub(r"^DA_(?:\d+_)?", "", value, flags=re.I)
        value = re.sub(r"(?<=[a-zA-Z])\d{2}(?=_|$)", "", value)
    name = re.sub(r"^(?:TFTSet|TFT|Set)\d*[_-](?:(?:Item|Augment|Artifact|OrnnItem)_)?",
                  "", str(value), flags=re.I)
    return " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.replace("_", " ")).split())


def player_damage(participant, participants):
    """Un zéro isolé est possible. Des zéros pour tout le salon ne sont pas exploitables."""
    def damage(p):
        value = p.get("total_damage_to_players")
        if value is None:
            value = p.get("totalDamageToPlayers")
        if type(value) is int and value >= 0:
            return value

    value = damage(participant)
    if value == 0 and not any(damage(p) for p in participants):
        return None
    return value


def history(engine, player, set_id, mode):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT match_id, top, mode, played_at, level, dmg, gold, last_round
            FROM trackertft_stats
            WHERE joueur=:id AND "set"=:set AND (:mode='ALL' OR mode=:mode)
                AND played_at IS NOT NULL AND top BETWEEN 1 AND 8
            ORDER BY played_at DESC, match_id DESC LIMIT 20
        """), dict(id=player.tft_id, set=set_id, mode=mode)).all()


def compositions(engine, guild, set_id, minimum, mode="ALL", player=None, order="avg_top"):
    """Une composition par partie et par joueur, indépendante de l'ordre des traits de Riot."""
    ids = [p.tft_id for p in accounts(engine, guild)
           if p.tft_id is not None and (player is None or player.tft_id == p.tft_id)]
    if not ids:
        return []
    with engine.connect() as conn:
        return conn.execute(text("""
            WITH traits AS (
                SELECT s.joueur, s.match_id, s.top, t.name,
                    row_number() OVER (PARTITION BY s.joueur,s.match_id
                        ORDER BY max(t.num_units) DESC, max(t.tier_current) DESC, t.name) AS position
                FROM trackertft_stats s
                JOIN trackertft_traits t ON t.id=s.match_id AND t.joueur=s.joueur
                WHERE s.joueur=ANY(:ids) AND s."set"=:set AND (:mode='ALL' OR s.mode=:mode)
                    AND s.top BETWEEN 1 AND 8 AND t.tier_current>0 AND t.name IS NOT NULL
                GROUP BY s.joueur,s.match_id,s.top,t.name
            ), comp AS (
                SELECT joueur,match_id,top, array_agg(name ORDER BY name) AS traits
                FROM traits WHERE position<=2 GROUP BY joueur,match_id,top
            )
            SELECT traits, count(*) AS games, avg(top) AS avg_top,
                100.0*count(*) FILTER (WHERE top=1)/count(*) AS wins,
                100.0*count(*) FILTER (WHERE top<=4)/count(*) AS top4
            FROM comp GROUP BY traits HAVING count(*)>=:minimum
            ORDER BY CASE WHEN :ordering='count' THEN count(*) END DESC,
                avg(top), count(*) DESC, traits LIMIT 10
        """), dict(ids=ids, set=set_id, mode=mode, minimum=minimum, ordering=order)).all()


def records(engine, guild, set_id, mode):
    """Résumé de chaque compte pour conserver les ex æquo lors de la présentation."""
    eligible = {p.tft_id: p.name for p in accounts(engine, guild) if p.tft_id is not None}
    if not eligible:
        return []
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT joueur, count(*) AS games, count(*) FILTER (WHERE top=1) AS wins,
                100.0*count(*) FILTER (WHERE top<=4)/count(*) AS top4,
                avg(top) AS placement, max(dmg) AS damage, max(gold) AS gold, max(level) AS level
            FROM trackertft_stats WHERE joueur=ANY(:ids) AND "set"=:set AND (:mode='ALL' OR mode=:mode)
                AND top BETWEEN 1 AND 8
            GROUP BY joueur ORDER BY joueur
        """), dict(ids=list(eligible), set=set_id, mode=mode)).all()
    return [(eligible[r.joueur], r) for r in rows]


def record_lines(players, minimum):
    for title, field, fmt in (
        ("Victoires", "wins", "{}"),
        ("Meilleure moyenne", "placement", "{:.2f}"),
        ("Taux de top 4", "top4", "{:.1f} %"),
        ("Dégâts en une partie", "damage", "{}"),
        ("Or restant", "gold", "{}"),
        ("Niveau atteint", "level", "{}"),
        ("Parties jouées", "games", "{}"),
    ):
        scores = [(name, getattr(row, field)) for name, row in players
                  if getattr(row, field) is not None
                  and (field not in ("placement", "top4") or row.games >= minimum)]
        if scores:
            best = (min if field == "placement" else max)(s for _, s in scores)
            winners = [name for name, score in scores if score == best]
            if field == "wins" and not best:
                continue
            names = ", ".join(winners[:5]) + (f" et {len(winners)-5} autres" if len(winners)>5 else "")
            yield f"**{title}** · {fmt.format(best)}\n{names}"
