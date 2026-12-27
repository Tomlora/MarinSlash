"""Aide à la décision privée fondée sur le calendrier et les manches réellement importées."""

from collections import defaultdict
from datetime import timedelta
from statistics import mean

from sqlalchemy import text

from . import calendar, trades
from .database import transaction
from .display import stamp
from .lineups import _entries
from .locks import week_bounds
from .scoring import PlayerGameStats, TeamGameStats, score_player, score_team
from .service import FantasyServiceError, _league_row
from .standings import best_lineup, corrections


def _target_week(conn, current):
    if current.locked or not current.matches:
        if not current.next_lock:
            raise FantasyServiceError("Aucune prochaine semaine datée. Consulte `/fantasy calendrier`.")
        start, _ = week_bounds(current.next_lock)
        offset = round((start - current.start) / timedelta(days=7))
        current = calendar.read_calendar(conn, offset=offset)
    if current.stale or not current.matches or not current.deadline or current.locked:
        raise FantasyServiceError("Calendrier incomplet ou périmé. Réessaie après la prochaine mise à jour.")
    return current


def _recent(conn, season, player_ids, team_ids):
    """Deux requêtes pour les deux effectifs, quel que soit le nombre de manches."""
    edits = corrections(conn, season)
    history = defaultdict(list)
    for kind, prefix, ids, model, score in (
        ("player", "j", player_ids, PlayerGameStats, score_player),
        ("team", "e", team_ids, TeamGameStats, score_team),
    ):
        fields = ", ".join("g.duration_seconds" if k == "duration_seconds" else f"s.{k}"
                           for k in model.__dataclass_fields__)
        rows = conn.execute(text(f"""
            SELECT * FROM (
                SELECT s.{kind}_id AS asset, g.id AS game, {fields},
                       row_number() OVER (PARTITION BY s.{kind}_id
                           ORDER BY coalesce(g.started_at,m.scheduled_at_utc) DESC, g.id DESC) AS position
                FROM fantasy.{kind}_game_stats s
                JOIN fantasy.game g ON g.id=s.game_id
                JOIN fantasy.match_schedule m ON m.id=g.schedule_id
                WHERE s.{kind}_id=ANY(:ids) AND m.status IN ('live','completed')
                  AND m.scheduled_at_utc>=:start AND m.scheduled_at_utc<:finish
            ) ranked WHERE position<=5
        """), dict(ids=ids, start=calendar.START, finish=calendar.END))
        for row in rows:
            values = {k: getattr(row, k) for k in model.__dataclass_fields__}
            values.update(edits.get((row.game, kind, row.asset), {}))
            history[f"{prefix}:{row.asset}"].append(score(model(**values)))
    return history


def project(samples, maps, mode):
    if not samples or not maps:
        return 0.0
    return round(mean(samples) * (1 if mode == "normalized" else maps), 3)


def _forecasts(conn, season, entries, week, mode):
    player_ids = [e.player.player_id for e in entries if e.player]
    team_ids = [e.team.team_id for e in entries if e.team]
    history = _recent(conn, season, player_ids, team_ids)
    affiliations = conn.execute(text("""
        SELECT 'j:' || p.id AS token, p.active AND t.active AS available, p.substitute,
               t.competition_code, t.name, t.short_name, t.external_id
        FROM fantasy.pro_player p
        LEFT JOIN fantasy.pro_player_team_history h ON h.player_id=p.id AND h.valid_until IS NULL
        LEFT JOIN fantasy.pro_team t ON h.team_id=t.id WHERE p.id=ANY(:players)
        UNION ALL
        SELECT 'e:' || id, active, false, competition_code, name, short_name, external_id
        FROM fantasy.pro_team WHERE id=ANY(:teams)
    """), dict(players=player_ids, teams=team_ids))
    forecasts = {}
    for row in affiliations:
        names = {name.casefold() for name in (row.name, row.short_name, row.external_id) if name}
        maps = sum(
            (match.best_of or 1) // 2 + 1
            for match in week.matches
            if row.competition_code == match.competition_code
            and any(label and label.casefold() in names for label in (match.team1_label, match.team2_label))
        )
        samples = history[row.token]
        if not row.available:
            detail = "hors effectif"
        elif not maps:
            detail = "sans série identifiée"
        elif not samples:
            detail = "sans historique"
        else:
            detail = f"{len(samples)} manche(s) récente(s) · {maps} prévue(s) au minimum"
        if row.substitute:
            detail += " · remplaçant annoncé"
        forecasts[row.token] = dict(
            score=project(samples, maps, mode) if row.available else 0.0,
            available=bool(row.available), detail=detail, missing=bool(row.available and maps and not samples),
            projected=bool(row.available and maps and samples),
        )
    return forecasts


def estimate(entries, forecasts):
    candidates = []
    actual = 0.0
    # À projection égale, préférer les titulaires actuels.
    for e in sorted(entries, key=lambda x: x.slot.value == "BENCH"):
        forecast = forecasts[trades._token(e)]
        if e.slot.value != "BENCH":
            actual += forecast["score"]
        if e.player and not forecast["available"]:
            continue
        candidates.append(dict(
            **forecast, name=trades._name(e), slot=e.slot.value,
            role=e.player.role.value if e.player else "TEAM",
            code=(e.player or e.team).competition.value,
        ))
    best = best_lineup(candidates)
    if not best:
        raise FantasyServiceError("Impossible de composer cinq titulaires disponibles. Consulte le marché.")
    return actual, sum(a["score"] for a in best), best


def _context(conn, league_id, guild_id, user):
    conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    season, managers = trades._context(conn, league_id, guild_id, user)
    league = _league_row(conn, league_id, guild_id)
    if season.scoring_rule_version != "riot_classic_v1":
        raise FantasyServiceError("Barème de cette saison non pris en charge.")
    week = _target_week(conn, calendar.read_calendar(conn))
    return season, managers, week, league.scoring_mode


def _explain(week, forecasts, mode):
    unit = "moyenne par poste" if mode == "normalized" else "moyenne × minimum de manches prévues"
    lines = [
        f"Semaine du {stamp(week.start, 'd')} · limite {stamp(week.deadline)}",
        f"Estimation indicative sur les 5 dernières manches au plus · {unit}.",
        "Participation supposée à chaque série identifiée, y compris pour les remplaçants annoncés.",
    ]
    missing = sum(f["missing"] for f in forecasts.values())
    if missing:
        lines.append(f"⚠️ {missing} choix sans historique comptés à zéro. Projection partielle.")
    if week.backup:
        lines.append("Calendrier de secours · " + ", ".join(week.backup))
    return lines


def assistant(*, league_id, guild_id, discord_user_id):
    with transaction() as conn:
        season, ids, week, mode = _context(conn, league_id, guild_id, discord_user_id)
        entries, _ = _entries(conn, season.id, ids[discord_user_id], week.now)
        forecasts = _forecasts(conn, season, entries, week, mode)
    lines = ["**Composition suggérée**", *_explain(week, forecasts, mode)]
    if not any(f["projected"] for f in forecasts.values()):
        lines.append("Pas encore de projection. Aucun choix avec historique et série identifiée cette semaine.")
        return "\n".join(lines)
    actual, optimal, best = estimate(entries, forecasts)
    lines.append(f"Actuelle **{actual:.2f}** → suggérée **{optimal:.2f}** pts ({optimal-actual:+.2f})")
    for a in best:
        change = "↑ " if a["slot"] == "BENCH" else ""
        lines.append(f"{change}`{a['role']}` {a['name'][:32]} · **{a['score']:.2f}** · {a['detail']}")
    if any(a["slot"] == "BENCH" for a in best):
        lines.append("↑ Promotion suggérée. Aucun changement appliqué.")
        if week.now >= week.start:
            lines.append("Utilise `/fantasy remplacer` pour faire entrer un joueur du banc.")
        elif week.start == week_bounds(week.now)[1]:
            lines.append("Pendant le verrouillage, prépare la semaine prochaine avec `/fantasy club plan`.")
    else:
        lines.append("Aucun changement suggéré.")
    return "\n".join(lines)


def simulate(*, league_id, guild_id, discord_user_id, recipient, offered, requested):
    with transaction() as conn:
        season, ids, week, mode = _context(conn, league_id, guild_id, discord_user_id)
        if recipient not in ids or recipient == discord_user_id:
            raise FantasyServiceError("Choisis un autre manager de cette Fantasy.")
        a, b = ids[discord_user_id], ids[recipient]
        x, y, before, after = trades._plan(conn, season, week, (a, b), {a: offered, b: requested})
        forecasts = _forecasts(conn, season, before[a] + before[b], week, mode)
    lines = ["**Simulation privée · aucune offre envoyée**", *_explain(week, forecasts, mode)]
    if not any(f["projected"] for f in forecasts.values()):
        lines.append(f"{trades._name(x)} ↔ {trades._name(y)} · échange compatible avec les deux effectifs.")
        lines.append("Historique ou calendrier insuffisant pour chiffrer son effet.")
        return "\n".join(lines)
    for uid, mid, outgoing in ((discord_user_id, a, x), (recipient, b, y)):
        current, ceiling, _ = estimate(before[mid], forecasts)
        future, potential, _ = estimate(after[mid], forecasts)
        f = forecasts[trades._token(outgoing)]
        lines.extend([
            f"\n<@{uid}> cède **{trades._name(outgoing)[:32]}** · {f['score']:.2f} pts · {f['detail']}",
            f"Titulaires · {current:.2f} → {future:.2f} ({future-current:+.2f})",
            f"Après optimisation · {ceiling:.2f} → {potential:.2f} ({potential-ceiling:+.2f})",
        ])
    lines.append("\nL’offre réelle reste soumise à la date limite et à l’accord du destinataire.")
    return "\n".join(lines)
