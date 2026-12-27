"""Calendrier e-sport et pronostics par serveur. Toutes les dates sont en UTC."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zlib import crc32

from sqlalchemy import text

from .fantasy.database import transaction
from .fantasy.locks import week_bounds
from .fantasy.providers.leaguepedia import cargo


OTHER_LEAGUES = {"LoL Champions Korea": "LCK", "LTA North": "LTA", "LTA South": "LTA"}
CALENDAR_SIZE = 4
HISTORY_SIZE = 10
RANKING_SIZE = 15


class VoteError(ValueError):
    """Message à transmettre au participant."""


def prepare():
    with transaction() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(20270187)"))
        if conn.scalar(text("SELECT to_regclass('pronostics.vote')")):
            return
        schema = Path(__file__).resolve().parents[1] / "scripts" / "pronostics.sql"
        conn.exec_driver_sql(schema.read_text(encoding="utf-8"))


def external_rows(rows):
    fixtures = {}
    for item in rows:
        row = item["title"]
        code = OTHER_LEAGUES.get(row.get("League"))
        if not code or row.get("HasTime") != "1" or not row.get("StartUTC"):
            continue
        key = row["MatchId"]
        if not key or key in fixtures:
            raise ValueError("Identifiant de série absent ou en double.")
        when = datetime.strptime(row["StartUTC"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        winner = None
        if row.get("IsNullified") == "1" or row.get("FF") in {"1", "2"}:
            status = "cancelled"
        elif row.get("Winner") in {"1", "2"}:
            status = "completed"
            winner = row.get("Team" + row["Winner"])
        elif int(row.get("Team1Score") or 0) + int(row.get("Team2Score") or 0):
            status = "live"
        else:
            status = "scheduled"
        fixtures[key] = dict(key=key, league=code, starts=when, team1=row.get("Team1"),
                             team2=row.get("Team2"), status=status, winner=winner)
    return list(fixtures.values())


def store_external(fixtures):
    if not fixtures:
        return 0
    with transaction() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(20270187)"))
        conn.execute(text("""
            INSERT INTO pronostics.external_match AS m
                (external_id,league,starts,team1,team2,status,winner,refreshed_at)
            VALUES (:key,:league,:starts,:team1,:team2,:status,:winner,clock_timestamp())
            ON CONFLICT (external_id) DO UPDATE SET
                starts=EXCLUDED.starts,team1=EXCLUDED.team1,team2=EXCLUDED.team2,
                status=EXCLUDED.status,winner=EXCLUDED.winner,refreshed_at=EXCLUDED.refreshed_at
            WHERE m.league=EXCLUDED.league AND (
                m.status='scheduled' OR EXCLUDED.status IN ('completed','cancelled')
                OR (m.status='live' AND EXCLUDED.status='live'))
        """), fixtures)
        return len(fixtures)


async def refresh_external():
    now = datetime.now(timezone.utc)
    names = ",".join(f"'{name}'" for name in OTHER_LEAGUES)
    rows = await cargo({
        "tables": "MatchSchedule=M,Tournaments=T",
        "fields": ("M.MatchId,M.DateTime_UTC=StartUTC,M.Team1,M.Team2,M.Winner,"
                   "M.Team1Score,M.Team2Score,M.FF,T.League,M.IsNullified,M.HasTime"),
        "where": (f"T.League IN ({names}) "
                  f"AND M.DateTime_UTC >= '{now-timedelta(days=60):%Y-%m-%d}' "
                  f"AND M.DateTime_UTC < '{now+timedelta(days=90):%Y-%m-%d}'"),
        "join_on": "M.OverviewPage=T.OverviewPage",
        "order_by": "M.DateTime_UTC,M.MatchId",
    })
    return await asyncio.to_thread(store_external, external_rows(rows))


# Pour les trois championnats partagés, lire le calendrier Fantasy sans dupliquer
# les appels réseau. Seules les séries complètes avec une majorité de manches
# gagnées par une équipe de l'affiche donnent des points.
_FANTASY = """
    SELECT 'f'||m.id AS fixture,m.competition_code AS league,m.scheduled_at_utc AS starts,
           m.team1_label AS team1,m.team2_label AS team2,m.status,
           CASE WHEN m.status='completed' AND g.games=m.games_expected AND g.w1+g.w2=g.games
                     AND g.games=g.numbers AND g.min_number=1 AND g.max_number=g.games
                     AND (m.best_of IS NULL OR (m.best_of IN (1,3,5) AND g.games<=m.best_of
                          AND greatest(g.w1,g.w2)=m.best_of/2+1))
                THEN CASE WHEN g.w1>g.w2 THEN m.team1_label
                          WHEN g.w2>g.w1 THEN m.team2_label END END AS winner,
           g.first_game,
           CASE WHEN m.external_id NOT LIKE 'riot:%' AND c.source='Leaguepedia'
                THEN least(c.refreshed_at,m.updated_at) END AS refreshed_at
    FROM fantasy.match_schedule m
    LEFT JOIN fantasy.schedule_coverage c ON c.competition_code=m.competition_code
        AND m.scheduled_at_utc>=c.window_start AND m.scheduled_at_utc<c.window_end
    LEFT JOIN LATERAL (
        SELECT min(started_at) AS first_game,count(*) AS games,count(DISTINCT game_number) AS numbers,
               min(game_number) AS min_number,max(game_number) AS max_number,
               count(*) FILTER (WHERE t.external_id=m.team1_label) AS w1,
               count(*) FILTER (WHERE t.external_id=m.team2_label) AS w2
        FROM fantasy.game g LEFT JOIN fantasy.pro_team t ON t.id=g.winner_team_id
        WHERE g.schedule_id=m.id
    ) g ON true
    UNION ALL
"""


def _calendar(conn):
    common = conn.scalar(text("SELECT to_regclass('fantasy.schedule_coverage')"))
    return "WITH sources AS (" + (_FANTASY if common else "") + """
        SELECT 'e'||id AS fixture,league,starts,team1,team2,status,winner,
               NULL::timestamptz AS first_game,refreshed_at
        FROM pronostics.external_match
    ), fixtures AS (
        SELECT s.*,least(starts,first_game,d.cutoff) AS cutoff
        FROM sources s LEFT JOIN pronostics.deadline d USING (fixture)
    ) """


def _remember(conn, rows):
    if rows:
        conn.execute(text("""
            INSERT INTO pronostics.deadline AS d (fixture,cutoff) VALUES (:fixture,:cutoff)
            ON CONFLICT (fixture) DO UPDATE SET cutoff=EXCLUDED.cutoff WHERE d.cutoff>EXCLUDED.cutoff
        """), [dict(fixture=m.fixture, cutoff=m.cutoff) for m in rows])


def suspended(match, now):
    if match.status != "scheduled" or now >= match.cutoff or match.first_game is not None:
        return "Votes clos"
    if not match.refreshed_at or now - match.refreshed_at > timedelta(hours=2):
        return "Calendrier à confirmer"
    teams = {(team or "").strip().casefold() for team in (match.team1, match.team2)}
    if len(teams) != 2 or teams & {"", "?", "tbd", "bye", "tba"}:
        return "Affiche à confirmer"
    return None


def token(match):
    """Détecter un changement d'affiche entre l'envoi du message et le clic."""
    return format(crc32(f"{match.team1}\0{match.team2}".encode()), "08x")


def calendar_window(now, next_match, weeks):
    """Prochaine semaine jouée ou semaine relative, avec les bornes de Fantasy."""
    if weeks is None:
        return week_bounds(next_match)
    if not weeks:
        return week_bounds(now)
    _, end = week_bounds(now)
    return week_bounds(end + timedelta(weeks=weeks-1, hours=12))


def calendar(league=None, page=1, weeks=None):
    with transaction() as conn:
        now = conn.scalar(text("SELECT clock_timestamp()"))
        source = _calendar(conn)
        criteria = "FROM fixtures WHERE status='scheduled' AND starts>:now AND (:league IS NULL OR league=:league)"
        params = dict(now=now, league=league)
        first = None
        if weeks is None:
            first = conn.scalar(text(source + "SELECT min(starts) " + criteria), params)
            if first is None:
                return [], 0, now
        start, end = calendar_window(now, first, weeks)
        selected = conn.execute(text(source + "SELECT *,count(*) OVER () AS total " + criteria + """
            AND starts>=:start AND starts<:end ORDER BY starts,fixture LIMIT :size OFFSET :skip
        """), dict(**params, start=start, end=end, size=CALENDAR_SIZE, skip=(page-1)*CALENDAR_SIZE)).all()
        _remember(conn, selected)
        return selected, selected[0].total if selected else 0, now


def vote(guild_id, user_id, fixture, side, expected):
    with transaction() as conn:
        # Mêmes verrous que les imports. Lire l'heure après leur acquisition.
        conn.execute(text("SELECT pg_advisory_xact_lock_shared(20270117)"))
        conn.execute(text("SELECT pg_advisory_xact_lock_shared(20270187)"))
        if not conn.scalar(text("""
            SELECT fixture FROM pronostics.deadline WHERE fixture=:fixture FOR UPDATE
        """), dict(fixture=fixture)):
            raise VoteError("Cette affiche est introuvable. Relance le calendrier.")
        match = conn.execute(text(_calendar(conn) + """
            SELECT * FROM fixtures WHERE fixture=:fixture
        """), dict(fixture=fixture)).first()
        if not match or token(match) != expected or side not in (1, 2):
            raise VoteError("Cette affiche a changé. Relance le calendrier.")
        error = suspended(match, conn.scalar(text("SELECT clock_timestamp()")))
        if error:
            raise VoteError(error + ".")
        pick = match.team1 if side == 1 else match.team2
        _remember(conn, [match])
        params = dict(guild=guild_id, user=user_id, fixture=fixture, a=match.team1,
                      b=match.team2, pick=pick, cutoff=match.cutoff)
        latest = conn.execute(text("""
            SELECT team1,team2,pick FROM pronostics.vote
            WHERE guild_id=:guild AND user_id=:user AND fixture=:fixture
            ORDER BY id DESC LIMIT 1
        """), params).first()
        if latest == (match.team1, match.team2, pick):
            return pick, match.cutoff
        inserted = conn.scalar(text("""
            INSERT INTO pronostics.vote (guild_id,user_id,fixture,team1,team2,pick,voted_at)
            SELECT :guild,:user,:fixture,:a,:b,:pick,stamp
            FROM (SELECT clock_timestamp() AS stamp) AS submission
            WHERE stamp<:cutoff RETURNING id
        """), params)
        if not inserted:
            raise VoteError("Votes clos.")
        return pick, match.cutoff


# Ne compter que le dernier vote avant le début réel, pour les mêmes équipes
# (même si l'ordre des camps a changé). Les corrections s'appliquent à la lecture.
_PICKS = """
    , picks AS (
        SELECT DISTINCT ON (v.user_id,v.fixture)
               v.user_id,v.pick,m.*,
               (v.voted_at<m.cutoff AND ((v.team1=m.team1 AND v.team2=m.team2)
                     OR (v.team1=m.team2 AND v.team2=m.team1))) IS TRUE AS valid
        FROM pronostics.vote v JOIN fixtures m USING (fixture)
        WHERE v.guild_id=:guild AND (:league IS NULL OR m.league=:league)
        AND (:user IS NULL OR v.user_id=:user)
        ORDER BY v.user_id,v.fixture,valid DESC,v.id DESC
    )
"""


def history(guild_id, user_id, league=None, page=1):
    with transaction() as conn:
        return conn.execute(text(_calendar(conn) + _PICKS + """
            SELECT *,count(*) OVER () AS total FROM picks ORDER BY starts DESC,fixture
            LIMIT :size OFFSET :skip
        """), dict(guild=guild_id, user=user_id, league=league, size=HISTORY_SIZE,
                   skip=(page-1)*HISTORY_SIZE)).all()


def leaderboard(guild_id, league=None, page=1):
    with transaction() as conn:
        return conn.execute(text(_calendar(conn) + _PICKS + """
            , totals AS (
                SELECT user_id,count(*) FILTER (WHERE pick=winner) AS points,count(*) AS games
                FROM picks WHERE valid AND status='completed' AND winner IN (team1,team2)
                GROUP BY user_id
            )
            SELECT *,rank() OVER (ORDER BY points DESC) AS position,count(*) OVER () AS total
            FROM totals ORDER BY points DESC,user_id LIMIT :size OFFSET :skip
        """), dict(guild=guild_id, user=None, league=league, size=RANKING_SIZE,
                   skip=(page-1)*RANKING_SIZE)).all()
