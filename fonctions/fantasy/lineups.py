"""Gestion privée de l'effectif et historique à l'instant de clôture."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text

from .calendar import Calendar, read_calendar
from .database import transaction
from .journal import record
from .models import Competition, PlayerAsset, PlayerRole, RosterEntry, RosterSlot, TeamAsset
from .roster import RosterValidationError, validate_final_roster
from .service import FantasyServiceError, _current_season_row, _league_row


@dataclass(frozen=True)
class Lineup:
    entries: tuple[RosterEntry, ...]
    calendar: Calendar
    eligible: bool
    unavailable: frozenset[int]


def _entries(conn, season_id, manager_id, cutoff):
    rows = conn.execute(
        text("""
        SELECT h.slot,h.player_id,h.team_id,
               coalesce(h.acquired_role,dp.draft_role,nullif(h.slot,'BENCH'),p.role) AS role,p.handle,p.active,
               t.name,coalesce(t.competition_code,h.acquired_competition,dp.draft_competition,(
                   SELECT team.competition_code FROM fantasy.pro_player_team_history ph
                   JOIN fantasy.pro_team team ON team.id=ph.team_id
                   WHERE ph.player_id=h.player_id AND ph.valid_from<=coalesce(dp.picked_at,h.valid_from)
                     AND (ph.valid_until IS NULL OR ph.valid_until>coalesce(dp.picked_at,h.valid_from))
                   ORDER BY ph.valid_from DESC,ph.id DESC LIMIT 1
               )) AS code,
               affiliation.valid_until
        FROM fantasy.roster_history h
        LEFT JOIN fantasy.draft d ON d.season_id=h.season_id
        LEFT JOIN fantasy.draft_pick dp ON dp.draft_id=d.id AND dp.player_id=h.player_id
        LEFT JOIN fantasy.pro_player p ON p.id=h.player_id
        LEFT JOIN fantasy.pro_team t ON t.id=h.team_id
        LEFT JOIN LATERAL (
            SELECT ph.valid_until FROM fantasy.pro_player_team_history ph
            WHERE ph.player_id=p.id AND ph.valid_from < :cutoff
            ORDER BY ph.valid_from DESC LIMIT 1
        ) affiliation ON true
        WHERE h.season_id=:season AND h.manager_id=:manager
          AND h.valid_from < :cutoff AND (h.valid_until IS NULL OR h.valid_until >= :cutoff)
        ORDER BY h.id
    """),
        dict(season=season_id, manager=manager_id, cutoff=cutoff),
    )
    entries, unavailable = [], set()
    for r in rows:
        if not r.code:
            raise FantasyServiceError("Affectation inconnue. Vérifie la synchronisation des effectifs.")
        code = Competition(r.code)
        if r.team_id:
            entries.append(RosterEntry(RosterSlot.TEAM, team=TeamAsset(r.team_id, r.name, code)))
        else:
            player = PlayerAsset(r.player_id, r.handle, PlayerRole(r.role), code)
            entries.append(RosterEntry(RosterSlot(r.slot), player=player))
            if not r.active or (r.valid_until and r.valid_until <= cutoff):
                unavailable.add(r.player_id)
    if len(entries) != 9:
        raise FantasyServiceError("Effectif incomplet. Vérifie la fin du draft avec `/fantasy draft_board`.")
    return tuple(entries), frozenset(unavailable)


def substitute(entries, name):
    choices = [
        e.player
        for e in entries
        if e.slot == RosterSlot.BENCH and e.player.handle.casefold() == name.strip().casefold()
    ]
    if len(choices) != 1:
        raise FantasyServiceError("Choisis un remplaçant de ton banc avec `/fantasy roster`.")
    new = choices[0]
    result, swaps = replace_starters(entries, {new.role.value: new.player_id}, ())
    old, new = swaps[0]
    return result, old, new


def replace_starters(entries, players, unavailable):
    """Valider les cinq titulaires ensemble, indépendamment de l'ordre des clés JSONB."""
    bench = {e.player.player_id: e.player for e in entries if e.slot == RosterSlot.BENCH}
    starters = {e.slot.value: e.player for e in entries if e.slot != RosterSlot.BENCH}
    swaps = []
    replacements = {}
    for role, player_id in players.items():
        new = bench.get(player_id)
        old = starters.get(role)
        if not new or not old or new.role.value != role or player_id in unavailable:
            raise FantasyServiceError("Banc modifié ou indisponible. Efface le plan et recommence.")
        swaps.append((old, new))
        replacements[old.player_id] = new
        replacements[new.player_id] = old
    result = tuple(
        RosterEntry(e.slot, player=replacements[e.player.player_id])
        if e.player and e.player.player_id in replacements
        else e
        for e in entries
    )
    try:
        validate_final_roster(result)
    except RosterValidationError as exc:
        raise FantasyServiceError(
            "Garde un titulaire par poste et au moins deux championnats parmi tes cinq titulaires."
        ) from exc
    return result, swaps


def _swap(conn, season, manager, old, new, deadline, *, at=None):
    # Le temps PostgreSQL est relu après acquisition des verrous, jamais à l'envoi Discord.
    if at is None:
        at = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    if at >= deadline:
        raise FantasyServiceError("La semaine vient de se verrouiller. Aucun changement enregistré.")
    args = dict(season=season, manager=manager, at=at, ids=[old.player_id, new.player_id])
    closed = conn.execute(
        text("""
        UPDATE fantasy.roster_history SET valid_until=:at
        WHERE season_id=:season AND manager_id=:manager AND valid_until IS NULL AND player_id=ANY(:ids)
    """),
        args,
    )
    if closed.rowcount != 2:
        raise FantasyServiceError("Historique incohérent, remplacement annulé.")
    # Libérer le poste avant de le réattribuer (index unique partiel).
    for player, slot, before in [(old, "BENCH", new.role.value), (new, new.role.value, "BENCH")]:
        args.update(player=player.player_id, slot=slot, before=before)
        changed = conn.execute(
            text("""
            UPDATE fantasy.roster_asset SET slot=:slot
            WHERE season_id=:season AND manager_id=:manager AND player_id=:player AND slot=:before
        """),
            args,
        )
        if changed.rowcount != 1:
            raise FantasyServiceError("Effectif modifié entre-temps. Relance `/fantasy roster`.")
        conn.execute(
            text("""
            INSERT INTO fantasy.roster_history
                (season_id,manager_id,player_id,slot,valid_from,reason,acquired_role,acquired_competition)
            VALUES (:season,:manager,:player,:slot,:at,'substitution',:role,:competition)
        """),
            dict(args, role=player.role.value, competition=player.competition.value),
        )


def ensure_open(week, season):
    """Même fenêtre pour les remplacements et les échanges entre managers."""
    if week.locked:
        raise FantasyServiceError(
            f"Les trois championnats sont verrouillés. Prochaine semaine <t:{int(week.end.timestamp())}:R>."
        )
    if week.stale or not week.matches or not week.deadline:
        raise FantasyServiceError("Calendrier en attente ou périmé. Vérifie `/fantasy calendrier`.")
    if (
        not season.starts_at
        or season.starts_at >= week.deadline
        or (season.ends_at and season.ends_at <= week.now)
    ):
        raise FantasyServiceError("La saison ne participe pas à cette journée.")


def get_lineup(*, league_id, guild_id, discord_user_id, promote=None, target=None) -> Lineup:
    edit = promote is not None
    with transaction() as conn:
        league = _league_row(conn, league_id, guild_id, for_update=edit)
        if league.status != "active":
            raise FantasyServiceError("Ton effectif sera prêt à la fin du draft.")
        manager = conn.execute(
            text("""
            SELECT id FROM fantasy.manager WHERE league_id=:league AND discord_user_id=:user AND enrolled
        """),
            dict(league=league_id, user=discord_user_id),
        ).scalar()
        if manager is None:
            raise FantasyServiceError("Tu ne participes pas à cette Fantasy.")
        if target and target != discord_user_id:
            if edit:
                raise FantasyServiceError("Seul le propriétaire de cet effectif peut le modifier.")
            manager = conn.execute(
                text("""
                SELECT id FROM fantasy.manager WHERE league_id=:league AND discord_user_id=:user AND enrolled
            """),
                dict(league=league_id, user=target),
            ).scalar()
            if manager is None:
                raise FantasyServiceError("Manager introuvable dans cette ligue.")
        season = _current_season_row(conn, league_id)
        week = read_calendar(conn, for_update=edit)
        eligible = bool(week.deadline and season.starts_at and season.starts_at < week.deadline)
        cutoff = week.deadline if eligible and week.locked else week.now
        entries, unavailable = _entries(conn, season.id, manager, cutoff)
        if edit:
            ensure_open(week, season)
            entries, old, new = substitute(entries, promote)
            if new.player_id in unavailable:
                raise FantasyServiceError("Ce joueur n'a plus d'équipe active.")
            _swap(conn, season.id, manager, old, new, week.deadline)
            record(conn, season.id, discord_user_id, "mercato", f"{new.handle} remplace {old.handle}")
            conn.execute(
                text("DELETE FROM fantasy.lineup_plan WHERE season_id=:s AND manager_id=:m"),
                dict(s=season.id, m=manager),
            )
        return Lineup(entries, week, eligible, unavailable)
