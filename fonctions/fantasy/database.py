from __future__ import annotations

import os
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import Connection


REQUIRED_SCHEMA_COLUMNS = {
    "competition": {"code", "display_name", "timezone", "active"},
    "play_week": {"starts_at", "ends_at", "locks_at"},
    "match_schedule": {
        "id",
        "external_id",
        "competition_code",
        "scheduled_at_utc",
        "status",
        "tournament",
        "best_of",
        "games_expected",
        "checked_at",
        "team1_label",
        "team2_label",
    },
    "sync_job": {"kind", "last_attempt_at", "last_success_at", "last_error", "source", "failing_since"},
    "game": {"id", "schedule_id", "external_game_id", "started_at", "duration_seconds", "source"},
    "player_game_stats": {
        "game_id",
        "player_id",
        "team_id",
        "kills",
        "deaths",
        "assists",
        "cs",
        "triple_kills",
        "quadra_kills",
        "penta_kills",
    },
    "team_game_stats": {"game_id", "team_id", "won", "barons", "dragons", "towers", "first_blood"},
    "round_report": {"season_id", "starts_at", "number", "payload", "closed_at", "reopened_by"},
    "season_archive": {"season_id", "summary"},
    "notice": {
        "season_id",
        "event_key",
        "channel_id",
        "body",
        "created_at",
        "expires_at",
        "delivered_at",
        "next_attempt",
        "private_user",
        "message_id",
        "attempt_count",
        "last_error",
        "failed_at",
    },
    "stat_correction": {
        "id",
        "season_id",
        "game_id",
        "kind",
        "asset_id",
        "field",
        "value",
        "author_id",
        "reason",
    },
    "schedule_coverage": {"competition_code", "refreshed_at", "window_start", "window_end", "source"},
    "supervision": {"guild_id", "channel_id"},
    "journal": {"season_id", "actor", "kind", "body"},
    "preference": {"season_id", "manager_id", "kind", "name"},
    "lineup_plan": {"season_id", "manager_id", "starts_at", "players"},
    "result_issue": {"external_id", "series", "reason", "since"},
    "manual_import": {"game_id", "author_id", "reason"},
    "league": {
        "draft_at",
        "draft_seconds",
        "draft_platform",
        "invite_digest",
        "channel_id",
        "announcements_enabled",
        "id",
        "guild_id",
        "name",
        "owner_discord_id",
        "status",
        "scoring_mode",
        "max_managers",
    },
    "season": {"id", "league_id", "name", "scoring_rule_version"},
    "manager": {"id", "league_id", "discord_user_id", "draft_position", "enrolled", "excluded"},
    "pro_team": {"id", "competition_code", "external_id", "name", "active"},
    "pro_player": {"id", "external_id", "handle", "role", "active", "substitute"},
    "pro_player_team_history": {
        "id",
        "player_id",
        "team_id",
        "valid_from",
        "valid_until",
    },
    "draft": {"id", "season_id", "status", "rounds", "pick_seconds", "pick_deadline", "paused"},
    "draft_pick": {
        "id",
        "draft_id",
        "picked_at",
        "overall_pick",
        "draft_role",
        "draft_competition",
        "round_number",
        "manager_id",
        "player_id",
        "team_id",
    },
    "trade": {
        "id",
        "season_id",
        "proposer_manager_id",
        "recipient_manager_id",
        "status",
        "sender_user",
        "receiver_user",
        "created_at",
        "resolved_at",
    },
    "trade_asset": {"trade_id", "from_manager_id", "player_id", "team_id"},
    "roster_asset": {
        "acquired_at",
        "id",
        "season_id",
        "manager_id",
        "player_id",
        "team_id",
        "slot",
    },
    "roster_history": {
        "acquired_role",
        "acquired_competition",
        "id",
        "season_id",
        "manager_id",
        "player_id",
        "team_id",
        "slot",
        "valid_from",
        "valid_until",
    },
}


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Return the Fantasy database engine using MarinSlash's PostgreSQL DSN.

    The connection setting is shared with the bot, but Fantasy data access is
    intentionally isolated from the historical DataFrame-based DB helpers.
    """
    dsn = os.environ.get("API_SQL")
    if not dsn:
        raise RuntimeError("API_SQL is not configured")
    return create_engine(dsn, echo=False, pool_pre_ping=True)


@contextmanager
def transaction() -> Iterator[Connection]:
    with get_engine().begin() as connection:
        yield connection


def prepare_season() -> None:
    """Install the additive migration once, even with multiple bot workers."""
    with transaction() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(20270115)"))
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        if not connection.execute(text("SELECT to_regclass('fantasy.play_week')")).scalar():
            connection.exec_driver_sql(
                Path(__file__).with_name("season_2027.sql").read_text(encoding="utf-8")
            )
        if not connection.execute(text("SELECT to_regclass('fantasy.operation_version')")).scalar():
            connection.exec_driver_sql(Path(__file__).with_name("operations.sql").read_text(encoding="utf-8"))
        if not connection.execute(text("SELECT 1 FROM fantasy.operation_version WHERE version=2")).scalar():
            connection.exec_driver_sql(Path(__file__).with_name("club.sql").read_text(encoding="utf-8"))
        if not connection.execute(text("SELECT 1 FROM fantasy.operation_version WHERE version=3")).scalar():
            connection.exec_driver_sql(
                Path(__file__).with_name("draft_history.sql").read_text(encoding="utf-8")
            )
        if not connection.execute(text("SELECT 1 FROM fantasy.operation_version WHERE version=4")).scalar():
            connection.exec_driver_sql(Path(__file__).with_name("delivery.sql").read_text(encoding="utf-8"))
        if not connection.execute(text("SELECT 1 FROM fantasy.operation_version WHERE version=5")).scalar():
            connection.exec_driver_sql(
                Path(__file__).with_name("draft_platform.sql").read_text(encoding="utf-8")
            )


def schema_is_ready() -> bool:
    with get_engine().connect() as connection:
        return bool(
            connection.execute(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM information_schema.schemata
                        WHERE schema_name = 'fantasy'
                    )
                    """
                )
            ).scalar_one()
        )


def schema_issues() -> list[str]:
    """Return missing Fantasy tables/columns without mutating the database."""
    with get_engine().connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'fantasy'
                """
            )
        ).all()

    actual: dict[str, set[str]] = {}
    for row in rows:
        actual.setdefault(str(row.table_name), set()).add(str(row.column_name))

    issues: list[str] = []
    for table_name, required_columns in REQUIRED_SCHEMA_COLUMNS.items():
        if table_name not in actual:
            issues.append(f"table manquante: fantasy.{table_name}")
            continue
        missing_columns = sorted(required_columns - actual[table_name])
        if missing_columns:
            issues.append(f"colonnes manquantes dans fantasy.{table_name}: " + ", ".join(missing_columns))
    return issues


def postgres_error_summary(exc: Exception) -> str:
    """Extract a concise PostgreSQL error without leaking connection details."""
    original = getattr(exc, "orig", None)
    if original is None:
        return type(exc).__name__

    sqlstate = getattr(original, "pgcode", None)
    diag = getattr(original, "diag", None)
    primary = getattr(diag, "message_primary", None) if diag is not None else None
    if not primary:
        primary = str(original).strip().splitlines()[0] if str(original).strip() else type(original).__name__

    if sqlstate:
        return f"SQLSTATE {sqlstate}: {primary}"
    return primary


def active_competitions() -> list[str]:
    with get_engine().connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT code
                FROM fantasy.competition
                WHERE active = TRUE
                ORDER BY code
                """
            )
        )
        return [row.code for row in rows]
