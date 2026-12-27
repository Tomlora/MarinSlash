"""Automatisation durable des tours, clôtures, rappels et bilans Discord."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import text

from fonctions.reliability import retry_delay

from .calendar import read_calendar
from .database import transaction
from .display import stamp
from .insights import recap, warnings
from .service import FantasyServiceError, _current_season_row, _league_row, _manager_rows, pick_asset
from .standings import _build
from .planning import launch_due, apply_due
from .journal import announce as _queue
from .forecast import forecast_text


LOGGER = logging.getLogger(__name__)


def advance_turns():
    launch_due()
    apply_due()
    with transaction() as conn:
        due = conn.execute(
            text("""
            SELECT d.id,l.id AS league_id,l.guild_id FROM fantasy.draft d
            JOIN fantasy.season s ON d.season_id=s.id JOIN fantasy.league l ON l.id=s.league_id
            WHERE l.status='draft' AND d.status='active' AND NOT d.paused
              AND d.pick_deadline<=clock_timestamp()
        """)
        ).all()
    for draft in due:
        try:
            pick_asset(
                league_id=draft.league_id,
                guild_id=draft.guild_id,
                discord_user_id=0,
                asset_type="player",
                asset_name="auto",
                _due_draft=draft.id,
            )
        except FantasyServiceError as exc:
            LOGGER.info("Draft %s · %s", draft.id, exc)
        except Exception:
            LOGGER.exception("Draft %s", draft.id)


def review_league(league_id, guild_id):
    with transaction() as conn:
        league = _league_row(conn, league_id, guild_id, for_update=True)
        if league.status != "active":
            return
        season = _current_season_row(conn, league_id)
        week = read_calendar(conn, for_update=True)
        # Ne pas certifier un tour sur une réponse incomplète ou de secours.
        if not week.stale and not week.backup:
            board = _build(conn, league, season, save=True)
            for i, (w, _) in enumerate(board.rounds):
                if w.closed and week.now < w.ends_at + timedelta(days=7):
                    _queue(
                        conn, league, season, f"recap:{i + 1}", recap(board, i), w.ends_at + timedelta(days=7)
                    )
        if week.stale or not week.matches or not week.deadline or week.locked:
            return
        key = week.start.date().isoformat()
        if week.deadline - week.now <= timedelta(hours=2):
            forecast = forecast_text(_build(conn, league, season))
            _queue(
                conn,
                league,
                season,
                f"lock:{key}",
                f"🔒 Clôture commune {stamp(week.deadline, 'R')}. Vérifie `/fantasy accueil`.\n{forecast}",
                week.deadline,
            )
        for manager in _manager_rows(conn, league_id):
            alerts = warnings(conn, season.id, manager.id, week)
            if alerts:
                _queue(
                    conn,
                    league,
                    season,
                    f"alert:{key}:{manager.discord_user_id}",
                    "⚠️ " + " · ".join(alerts) + "\nVérifie ton effectif avant " + stamp(week.deadline),
                    week.deadline,
                    manager.discord_user_id,
                )


def set_monitor(guild, channel):
    with transaction() as conn:
        if not channel:
            conn.execute(text("DELETE FROM fantasy.supervision WHERE guild_id=:g"), dict(g=guild))
            return "Alertes administratives désactivées."
        conn.execute(
            text("""INSERT INTO fantasy.supervision (guild_id,channel_id) VALUES (:g,:c)
            ON CONFLICT (guild_id) DO UPDATE SET channel_id=EXCLUDED.channel_id"""),
            dict(g=guild, c=channel),
        )
        return f"Alertes administratives dans <#{channel}>."


def monitor():
    """Un seul avertissement quotidien par ligue, avec diagnostic dans la boîte du propriétaire."""
    with transaction() as conn:
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        problems = [
            f"Import {r.kind} en échec depuis {stamp(r.failing_since, 'R')}"
            for r in conn.execute(
                text("""
            SELECT kind,failing_since FROM fantasy.sync_job WHERE failing_since<now()-interval '2 hours'""")
            )
        ]
        # Une série de secours sans équivalent après le retour du calendrier
        # principal ne recevra jamais de résultats par l'import des manches.
        blocked, unmatched, example = conn.execute(
            text("""
            WITH late AS (
                SELECT m.*, m.external_id LIKE 'riot:%' AND c.source='Leaguepedia'
                    AND c.refreshed_at>=m.scheduled_at_utc AND m.scheduled_at_utc>=c.window_start
                    AND m.scheduled_at_utc<c.window_end AS unmatched
                FROM fantasy.match_schedule m LEFT JOIN fantasy.schedule_coverage c USING (competition_code)
                WHERE m.status IN ('scheduled','live','completed')
                  AND m.scheduled_at_utc<now()-interval '12 hours'
            )
            SELECT count(*) FILTER (WHERE unmatched IS NOT TRUE AND status='completed'
                       AND (games_expected IS NULL OR games_expected>(
                            SELECT count(*) FROM fantasy.game WHERE schedule_id=m.id))),
                   count(*) FILTER (WHERE unmatched),
                   min(competition_code || ' ' || external_id) FILTER (WHERE unmatched)
            FROM late m""")
        ).one()
        if blocked:
            problems.append(f"{blocked} série(s) en attente depuis plus de 12 h")
        if unmatched:
            problems.append(f"{unmatched} série(s) de secours sans correspondance Leaguepedia depuis plus de 12 h ({example})")
        failed = conn.execute(
            text("""SELECT count(*) FROM fantasy.result_issue i JOIN fantasy.match_schedule m
           ON i.series=m.external_id WHERE i.since<now()-interval '2 hours' AND m.status IN ('live','completed')
           AND (m.games_expected IS NULL OR m.games_expected>(SELECT count(*) FROM fantasy.game WHERE schedule_id=m.id))""")
        ).scalar()
        if failed:
            problems.append(f"{failed} manche(s) rejetée(s) depuis plus de 2 h")
        for league in conn.execute(
            text("""SELECT id,guild_id,owner_discord_id,channel_id,status FROM fantasy.league
                    WHERE status IN ('registration','draft','active')""")
        ).all():
            season = _current_season_row(conn, league.id)
            issues = problems.copy()
            if (
                league.status == "active"
                and conn.execute(
                    text("""SELECT 1 FROM fantasy.play_week w
                WHERE w.locks_at>:start AND w.ends_at<now()-interval '6 hours'
                AND EXISTS (SELECT FROM fantasy.match_schedule m WHERE m.scheduled_at_utc>=w.starts_at
                   AND m.scheduled_at_utc<w.ends_at AND m.status IN ('completed','live','scheduled'))
                AND NOT EXISTS (SELECT FROM fantasy.round_report r WHERE r.season_id=:s
                   AND r.starts_at=w.starts_at AND r.closed_at IS NOT NULL) LIMIT 1"""),
                    dict(start=season.starts_at, s=season.id),
                ).scalar()
            ):
                issues.append("Journée bloquée depuis plus de 6 h")
            if issues:
                conn.execute(
                    text("""INSERT INTO fantasy.notice (season_id,event_key,channel_id,body,expires_at)
                    SELECT :s,:key,channel_id,:body,now()+interval '1 day' FROM fantasy.supervision
                    WHERE guild_id=:g ON CONFLICT DO NOTHING"""),
                    dict(
                        s=season.id,
                        key=f"admin:{now.date()}",
                        g=league.guild_id,
                        body=f"⚠️ Fantasy nº {league.id} · " + " · ".join(issues),
                    ),
                )
                _queue(
                    conn,
                    league,
                    season,
                    f"health:{now.date()}",
                    "⚠️ " + " · ".join(issues) + " · Consulter /fantasy_db_status avec un administrateur.",
                    now + timedelta(days=1),
                    league.owner_discord_id,
                )


def review_all():
    with transaction() as conn:
        leagues = conn.execute(text("SELECT id,guild_id FROM fantasy.league WHERE status='active'")).all()
    for league in leagues:
        try:
            review_league(league.id, league.guild_id)
        except Exception:
            LOGGER.exception("Clôture Fantasy %s", league.id)
    monitor()


NOTICE_PENDING = """
    FROM fantasy.notice n
    JOIN fantasy.season s ON s.id=n.season_id JOIN fantasy.league l ON l.id=s.league_id
    WHERE n.delivered_at IS NULL AND n.expires_at>now() AND l.status<>'cancelled'
      AND CASE
          WHEN n.event_key LIKE 'offer:%' THEN n.channel_id=0 AND EXISTS (
              SELECT FROM fantasy.trade t JOIN fantasy.play_week w
                  ON t.created_at>=w.starts_at AND t.created_at<w.ends_at
              WHERE t.season_id=n.season_id AND 'offer:' || t.id=n.event_key
                AND t.receiver_user=n.private_user AND t.status='pending' AND w.locks_at>now())
          WHEN n.event_key LIKE 'admin:%' THEN n.channel_id=(
              SELECT channel_id FROM fantasy.supervision WHERE guild_id=l.guild_id)
          ELSE n.channel_id=l.channel_id END
      AND (n.private_user IS NULL OR EXISTS (
          SELECT FROM fantasy.manager m WHERE m.league_id=l.id
          AND m.discord_user_id=n.private_user AND m.enrolled))
"""


def take_notices(limit=12):
    """Un bail de deux minutes par tentative, récupérable après un arrêt brutal."""
    with transaction() as conn:
        return conn.execute(
            text(f"""
            WITH due AS (
                SELECT n.season_id,n.event_key,l.guild_id {NOTICE_PENDING}
                  AND n.next_attempt<=now()
                ORDER BY n.expires_at, n.created_at LIMIT :limit FOR UPDATE OF n SKIP LOCKED
            )
            UPDATE fantasy.notice n SET next_attempt=now()+interval '2 minutes',
                attempt_count=n.attempt_count+1
            FROM due WHERE n.season_id=due.season_id AND n.event_key=due.event_key
            RETURNING n.*,due.guild_id
        """),
            dict(limit=limit),
        ).all()


# Une reprise de draft peut recréer la même clé. Une réponse de l'ancienne
# tentative ne doit modifier ni le nouveau tour ni le bail d'un autre worker.
_CLAIM = """
    n.season_id=:season AND n.event_key=:key AND n.created_at=:created
    AND n.channel_id=:channel AND n.attempt_count=:attempt AND n.next_attempt=:lease
    AND n.delivered_at IS NULL
"""


def _claim(notice):
    return dict(
        season=notice.season_id, key=notice.event_key, created=notice.created_at,
        channel=notice.channel_id, attempt=notice.attempt_count, lease=notice.next_attempt,
    )


def still_pending(notice):
    """Revérifier la destination et l'échéance après la résolution Discord."""
    with transaction() as conn:
        return conn.execute(
            text(f"SELECT EXISTS (SELECT 1 {NOTICE_PENDING} AND {_CLAIM} AND n.next_attempt>now())"),
            _claim(notice),
        ).scalar_one()


def failed(notice, reason):
    """Garder la dernière catégorie d'erreur, sans message privé ni réponse HTTP."""
    with transaction() as conn:
        conn.execute(
            text(f"""
            UPDATE fantasy.notice n SET last_error=:reason, failed_at=now(),
                next_attempt=least(n.expires_at, now()+:delay) WHERE {_CLAIM}
            """),
            dict(_claim(notice), reason=reason, delay=retry_delay(notice.attempt_count)),
        )


def recap_details(notice):
    number = int(notice.event_key.split(":")[1])
    with transaction() as conn:
        season = conn.execute(
            text("SELECT * FROM fantasy.season WHERE id=:s"), dict(s=notice.season_id)
        ).one()
        league = _league_row(conn, season.league_id, notice.guild_id)
        if _current_season_row(conn, league.id).id != season.id:
            return None, number, None
        board = _build(conn, league, season)
        old = conn.execute(
            text("""SELECT message_id FROM fantasy.notice WHERE season_id=:s
             AND channel_id=:channel AND message_id IS NOT NULL AND (event_key=:key OR event_key LIKE :pattern)
             ORDER BY created_at DESC LIMIT 1"""),
            dict(
                s=season.id, channel=notice.channel_id, key=f"recap:{number}", pattern=f"revision:{number}:%"
            ),
        ).scalar()
        return board, number, old


def delivered(notice, message_id=None):
    with transaction() as conn:
        conn.execute(
            text(f"""
            UPDATE fantasy.notice n SET delivered_at=now(),message_id=:mid,
                last_error=NULL,failed_at=NULL WHERE {_CLAIM}
            """),
            dict(_claim(notice), mid=message_id),
        )
