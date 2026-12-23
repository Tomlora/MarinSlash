"""Automatisation durable des tours, clôtures, rappels et bilans Discord."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import text

from .calendar import read_calendar
from .database import transaction
from .display import stamp
from .insights import recap, warnings
from .service import FantasyServiceError, _current_season_row, _league_row, _manager_rows, pick_asset
from .standings import _build


LOGGER = logging.getLogger(__name__)


def advance_turns():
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


def _queue(conn, league, season, key, body, expires, private=None):
    if not league.channel_id:
        return
    conn.execute(
        text("""
        INSERT INTO fantasy.notice (season_id,event_key,channel_id,body,expires_at,private_user)
        VALUES (:season,:key,:channel,:body,:expires,:private) ON CONFLICT DO NOTHING
    """),
        dict(
            season=season.id,
            key=key,
            channel=league.channel_id,
            expires=expires,
            body=f"**Fantasy nº {league.id}** · {body}"[:1950],
            private=private,
        ),
    )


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
        if not league.channel_id or not week.matches or not week.deadline or week.locked:
            return
        key = week.start.date().isoformat()
        if week.deadline - week.now <= timedelta(hours=2):
            _queue(
                conn,
                league,
                season,
                f"lock:{key}",
                f"🔒 Clôture commune {stamp(week.deadline, 'R')}. Vérifie `/fantasy accueil`.",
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


def review_all():
    with transaction() as conn:
        leagues = conn.execute(text("SELECT id,guild_id FROM fantasy.league WHERE status='active'")).all()
    for league in leagues:
        try:
            review_league(league.id, league.guild_id)
        except Exception:
            LOGGER.exception("Clôture Fantasy %s", league.id)


def take_notices():
    with transaction() as conn:
        return conn.execute(
            text("""
            WITH due AS (
                SELECT n.season_id,n.event_key,l.guild_id FROM fantasy.notice n
                JOIN fantasy.season s ON s.id=n.season_id JOIN fantasy.league l ON l.id=s.league_id
                WHERE n.delivered_at IS NULL AND n.next_attempt<=now() AND n.expires_at>now()
                  AND n.channel_id=l.channel_id AND (n.private_user IS NULL OR EXISTS (
                      SELECT FROM fantasy.manager m WHERE m.league_id=l.id
                      AND m.discord_user_id=n.private_user AND m.enrolled))
                ORDER BY n.expires_at LIMIT 12 FOR UPDATE OF n SKIP LOCKED
            )
            UPDATE fantasy.notice n SET next_attempt=now()+interval '2 minutes'
            FROM due WHERE n.season_id=due.season_id AND n.event_key=due.event_key
            RETURNING n.*,due.guild_id
        """)
        ).all()


def delivered(notice):
    with transaction() as conn:
        conn.execute(
            text("""
            UPDATE fantasy.notice SET delivered_at=now() WHERE season_id=:season AND event_key=:key
        """),
            dict(season=notice.season_id, key=notice.event_key),
        )
