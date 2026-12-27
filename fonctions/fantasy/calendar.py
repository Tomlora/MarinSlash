"""Persist the published calendar and keep a conservative deadline per Fantasy week."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from .database import transaction
from .locks import LOCKABLE_STATUSES, YEAR, week_bounds
from .models import Competition
from .providers.base import ProviderMatch
from .sync import FantasySyncError


START = datetime(YEAR, 1, 1, tzinfo=timezone.utc)
END = datetime(YEAR + 1, 1, 1, tzinfo=timezone.utc)


def advance_deadline(connection, at, cutoff):
    start, end = week_bounds(at)
    connection.execute(text("""
        INSERT INTO fantasy.play_week AS w (starts_at, ends_at, locks_at)
        VALUES (:start, :end, :cutoff)
        ON CONFLICT (starts_at) DO UPDATE SET locks_at=EXCLUDED.locks_at
        WHERE w.locks_at > EXCLUDED.locks_at
    """), dict(start=start, end=end, cutoff=max(start, cutoff)))


def _retire_backups(conn):
    """Rapprocher les affiches sans effacer les autres séries d'une réponse partielle."""

    def pairing(code, a, b):
        names = frozenset((label or "").strip().casefold() for label in (a, b))
        if len(names) == 2 and not names.intersection({"", "tbd", "?"}):
            return code, names

    # Le calendrier public peut nommer le split « Winter » là où
    # Leaguepedia fournit « LEC 2027 Winter ».
    prefixes = {c.value.casefold() for c in Competition} | {str(YEAR)}

    def split_name(match):
        return tuple(word for word in (match.tournament or "").casefold().split() if word not in prefixes)

    # Comparer les deux calendriers persistés après insertion, y compris si une
    # nouvelle panne fait réapparaître un ancien horaire de secours.
    primary = defaultdict(list)
    backups = defaultdict(list)
    for row in conn.execute(text("""
        SELECT id,external_id,competition_code,team1_label,team2_label,scheduled_at_utc,tournament,status
        FROM fantasy.match_schedule
        WHERE scheduled_at_utc>=:start AND scheduled_at_utc<:end
    """), dict(start=START, end=END)):
        key = pairing(row.competition_code, row.team1_label, row.team2_label)
        if key:
            target = backups if row.external_id.startswith("riot:") else primary
            target[key].append(row)

    def week(match):
        return week_bounds(match.scheduled_at_utc)[0]

    retired = []
    for key, rows in backups.items():
        published = primary.get(key, [])
        if not published:
            continue
        main_weeks = Counter(map(week, published))
        backup_weeks = Counter(map(week, rows))
        main_counts = Counter(map(split_name, published))
        backup_counts = Counter(map(split_name, rows))
        for row in rows:
            if row.status not in LOCKABLE_STATUSES:
                continue
            # Une réponse partielle ne peut pas retirer plusieurs matchs retour
            # pour une seule affiche publiée, même lors d'une nouvelle tentative.
            start = week(row)
            if main_weeks[start] >= backup_weeks[start]:
                retired.append(row.id)
                continue
            split = split_name(row)
            if split and not main_weeks[start] and backup_counts[split] == main_counts[split] == 1:
                moved = next(m for m in published if split_name(m) == split)
                if not backup_weeks[week(moved)]:
                    retired.append(row.id)
    if retired:
        conn.execute(text("""
            UPDATE fantasy.match_schedule SET status='cancelled', updated_at=now() WHERE id=ANY(:ids)
        """), dict(ids=retired))


def store_schedule(matches: list[ProviderMatch]) -> int:
    if not matches or len({m.external_id for m in matches}) != len(matches):
        raise FantasySyncError("Calendrier absent ou incohérent, derniers horaires conservés.")
    with transaction() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(20270117)"))
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        verified = {}
        for match in matches:
            if match.status in LOCKABLE_STATUSES:
                source = "LoL Esports" if match.external_id.startswith("riot:") else "Leaguepedia"
                verified.setdefault((match.competition.value, source), []).append(match.scheduled_at_utc)
        deadlines = {}
        rows = []
        for m in matches:
            at = m.scheduled_at_utc
            if at.tzinfo is None or not START <= at < END or not m.external_id:
                raise FantasySyncError("Date ou identifiant de série invalide.")
            if m.status in LOCKABLE_STATUSES:
                start, _ = week_bounds(at)
                cutoff = min(at, now) if m.status in {"live", "completed"} else at
                deadlines[start] = min(deadlines.get(start, at), cutoff)
            rows.append(dict(key=m.external_id, code=m.competition.value, name=m.tournament,
                             at=at, t1=m.team1_external_id, t2=m.team2_external_id,
                             status=m.status, bo=m.best_of, games=m.games_expected))
        for (code, source), dates in verified.items():
            first, last = START, END
            if source == "LoL Esports":
                first, last = week_bounds(min(dates))[0], week_bounds(max(dates))[1]
                # Pas de deuxième série pour une semaine déjà importée de Leaguepedia.
                existing = conn.execute(text("""
                    SELECT scheduled_at_utc FROM fantasy.match_schedule WHERE competition_code=:code
                    AND external_id NOT LIKE 'riot:%' AND status IN ('scheduled','live','completed')
                    AND scheduled_at_utc BETWEEN :first AND :last
                """), dict(code=code, first=first, last=last)).scalars()
                known = {week_bounds(at)[0] for at in existing}
                rows = [r for r in rows if r["code"] != code or not r["key"].startswith("riot:")
                        or week_bounds(r["at"])[0] not in known]
            conn.execute(text("""
                INSERT INTO fantasy.schedule_coverage
                    (competition_code,refreshed_at,window_start,window_end,source)
                VALUES (:code,clock_timestamp(),:first,:last,:source)
                ON CONFLICT (competition_code) DO UPDATE SET refreshed_at=EXCLUDED.refreshed_at,
                    window_start=EXCLUDED.window_start,window_end=EXCLUDED.window_end,source=EXCLUDED.source
            """), dict(code=code, first=first, last=last, source=source))
        for start, cutoff in sorted(deadlines.items()):
            advance_deadline(conn, start, cutoff)
        if not rows:
            return len(matches)
        # A partial response never removes matches or pushes back a deadline.
        conn.execute(text("""
            INSERT INTO fantasy.match_schedule AS old
                (external_id, competition_code, tournament, scheduled_at_utc, team1_label,
                 team2_label, status, best_of, games_expected, updated_at)
            VALUES (:key, :code, :name, :at, :t1, :t2, :status, :bo, :games, now())
            ON CONFLICT (external_id) DO UPDATE SET
                tournament=EXCLUDED.tournament,
                scheduled_at_utc=CASE WHEN old.status='completed' OR EXISTS (
                    SELECT 1 FROM fantasy.game WHERE schedule_id=old.id
                ) THEN least(old.scheduled_at_utc, EXCLUDED.scheduled_at_utc)
                  ELSE EXCLUDED.scheduled_at_utc END,
                team1_label=EXCLUDED.team1_label, team2_label=EXCLUDED.team2_label,
                status=EXCLUDED.status, best_of=EXCLUDED.best_of,
                games_expected=EXCLUDED.games_expected, updated_at=now()
            WHERE old.competition_code=EXCLUDED.competition_code
              AND (old.status <> 'completed' OR EXCLUDED.status IN ('completed','cancelled'))
              -- Une série à venir réellement revue garde son propre horodatage de fraîcheur.
              AND (EXCLUDED.status='scheduled' OR (old.scheduled_at_utc,old.team1_label,old.team2_label,old.status,
                   old.best_of,old.games_expected,old.tournament) IS DISTINCT FROM
                  (EXCLUDED.scheduled_at_utc,EXCLUDED.team1_label,EXCLUDED.team2_label,
                   EXCLUDED.status,EXCLUDED.best_of,EXCLUDED.games_expected,EXCLUDED.tournament))
        """), rows)
        _retire_backups(conn)
    return len(matches)


@dataclass(frozen=True)
class Calendar:
    now: datetime
    start: datetime
    end: datetime
    deadline: datetime | None
    refreshed: datetime | None
    matches: tuple
    pool: dict
    next_lock: datetime | None
    pool_notice: str | None = None
    missing: tuple = ()
    backup: tuple = ()

    @property
    def locked(self):
        return self.deadline is not None and self.now >= self.deadline

    @property
    def stale(self):
        return bool(self.missing) or not self.refreshed or self.now - self.refreshed > timedelta(hours=2)


def read_calendar(conn, *, offset=0, for_update=False) -> Calendar:
    if for_update:
        conn.execute(text("SELECT pg_advisory_xact_lock_shared(20270117)"))
    now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    start, end = week_bounds(now)
    if offset:
        start, end = week_bounds(end + timedelta(days=(offset - 1) * 7, hours=12))
    deadline = conn.execute(text("""
        SELECT locks_at FROM fantasy.play_week WHERE starts_at=:start
    """), {"start": start}).scalar()
    coverage = conn.execute(text("""
        SELECT competition_code,refreshed_at,source FROM fantasy.schedule_coverage
        WHERE window_start<=greatest(:start,:begin) AND window_end>=least(:end,:finish)
    """), dict(start=start, end=end, begin=START, finish=END)).all()
    missing = tuple(c.value for c in Competition if not any(
        r.competition_code == c.value and now-r.refreshed_at <= timedelta(hours=2) for r in coverage))
    backup = tuple(r.competition_code for r in coverage if r.source == "LoL Esports")
    refreshed = min((r.refreshed_at for r in coverage), default=None)
    matches = conn.execute(text("""
        SELECT competition_code, scheduled_at_utc, team1_label, team2_label, best_of, status,
               games_expected, (SELECT count(*) FROM fantasy.game g WHERE g.schedule_id=m.id) AS games
        FROM fantasy.match_schedule m
        WHERE scheduled_at_utc >= :start AND scheduled_at_utc < :end
          AND status IN ('scheduled','live','completed')
        ORDER BY scheduled_at_utc, external_id
    """), {"start": start, "end": end}).all()
    pool = dict(conn.execute(text("""
        SELECT competition_code,count(*) FROM fantasy.pro_team WHERE active GROUP BY competition_code
    """)).all())
    next_lock = conn.execute(text("""
        SELECT min(locks_at) FROM fantasy.play_week w WHERE starts_at>=:end
        AND EXISTS (SELECT FROM fantasy.match_schedule m
                    WHERE m.scheduled_at_utc>=w.starts_at AND m.scheduled_at_utc<w.ends_at
                      AND m.status IN ('scheduled','live','completed'))
    """), {"end": end}).scalar()
    notice = conn.execute(text("""
        SELECT last_error FROM fantasy.sync_job WHERE kind='pool' AND source='leaguepedia-2027'
    """)).scalar()
    return Calendar(now, start, end, deadline, refreshed, tuple(matches), pool, next_lock, notice, missing, backup)


def get_calendar(offset=None) -> Calendar:
    with transaction() as conn:
        current = read_calendar(conn, offset=offset or 0)
        if offset is None and not current.matches and current.next_lock:
            next_start, _ = week_bounds(current.next_lock)
            weeks = round((next_start - current.start) / timedelta(days=7))
            return read_calendar(conn, offset=weeks)
        return current


def pending_series() -> dict[str, Competition]:
    with transaction() as conn:
        rows = conn.execute(text("""
            SELECT m.external_id, m.competition_code
            FROM fantasy.match_schedule m
            WHERE scheduled_at_utc >= :start AND scheduled_at_utc < :end
              AND scheduled_at_utc <= now() AND status IN ('live','completed') AND external_id NOT LIKE 'riot:%'
              AND (games_expected IS NULL OR games_expected >
                  (SELECT count(*) FROM fantasy.game g WHERE g.schedule_id=m.id))
            ORDER BY checked_at NULLS FIRST, scheduled_at_utc DESC, m.id LIMIT 5
        """), {"start": START, "end": END})
        return {r.external_id: Competition(r.competition_code) for r in rows}
