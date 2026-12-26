"""Travaux persistants et indépendants, communs au démarrage et à la commande admin."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import text

from .calendar import END, START, pending_series, store_schedule
from .database import prepare_season, transaction
from .models import Competition
from .providers.leaguepedia import LeaguepediaPlayerProvider, LeaguepediaProviderError
from .providers.season import LeaguepediaSchedule, fetch_games
from .providers.backup import backup_schedule
from .results import store_games
from .sync import FantasySyncError, sync_player_pool
from .trades import expire_offers


LOGGER = logging.getLogger(__name__)
INTERVALS = {"schedule": 30, "results": 15, "pool": 720}
LABELS = {"schedule": "Calendrier", "results": "Résultats", "pool": "Effectifs"}


def claim(kind, force):
    # La réservation expire même si le processus s'arrête pendant un appel HTTP.
    minutes = 2 if force else INTERVALS[kind]
    with transaction() as conn:
        return conn.execute(
            text("""
            INSERT INTO fantasy.sync_job AS job (kind, last_attempt_at, source)
            VALUES (:kind, clock_timestamp(), 'leaguepedia-2027')
            ON CONFLICT (kind) DO UPDATE SET last_attempt_at=clock_timestamp(),
                source=EXCLUDED.source, last_success_at=CASE WHEN job.source=EXCLUDED.source
                    THEN job.last_success_at END
            WHERE job.last_attempt_at IS NULL OR job.last_attempt_at <= clock_timestamp()-:delay
            RETURNING last_attempt_at
        """),
            dict(kind=kind, delay=timedelta(minutes=minutes)),
        ).scalar()


def finish(kind, token, error):
    with transaction() as conn:
        conn.execute(
            text("""
            UPDATE fantasy.sync_job SET last_error=:error,
              failing_since=CASE WHEN :success THEN NULL ELSE coalesce(failing_since,clock_timestamp()) END,
              last_success_at=CASE WHEN :success THEN clock_timestamp() ELSE last_success_at END
            WHERE kind=:kind AND last_attempt_at=:token
        """),
            dict(kind=kind, token=token, error=error, success=error is None),
        )


async def run_job(kind):
    if kind == "schedule":
        try:
            matches = await LeaguepediaSchedule().fetch_schedule(Competition, START, END)
        except (LeaguepediaProviderError, KeyError, ValueError, TimeoutError):
            LOGGER.warning("Calendrier primaire indisponible", exc_info=True)
            matches = []
        missing = set(Competition) - {m.competition for m in matches if m.status != "cancelled"}
        if missing:
            try:
                matches.extend(await backup_schedule(missing))
            except Exception:
                LOGGER.warning("Calendrier de secours indisponible", exc_info=True)
        count = await asyncio.to_thread(store_schedule, matches)
        return f"{count} séries datées"
    if kind == "results":
        series = await asyncio.to_thread(pending_series)
        if not series:
            return "à jour pour les séries publiées"
        rejected = []
        games = await fetch_games(series, rejected=rejected)
        count = await asyncio.to_thread(store_games, series, games, rejected)
        issues = f" · {len(rejected)} manche(s) V5 rejetée(s)" if rejected else ""
        return f"{count} nouvelles manches{issues} · données manquantes revérifiées automatiquement"
    pool = await sync_player_pool(LeaguepediaPlayerProvider())
    return f"{pool.teams_seen} équipes · {pool.players_seen} joueurs"


async def refresh(*, force=False) -> list[str]:
    await asyncio.to_thread(prepare_season)
    lines = []
    for kind, label in LABELS.items():
        token = await asyncio.to_thread(claim, kind, force)
        if not token:
            if force:
                lines.append(f"⏳ {label} · déjà lancé récemment")
            continue
        error = None
        try:
            summary = await run_job(kind)
        except (LeaguepediaProviderError, FantasySyncError) as exc:
            error = str(exc)
            LOGGER.info("Fantasy %s : %s", kind, error)
        except Exception as exc:
            error = f"Échec de l'import ({type(exc).__name__})"
            LOGGER.exception("Fantasy %s", kind)
        await asyncio.to_thread(finish, kind, token, error)
        lines.append(f"⚠️ {label} · {error}" if error else f"✅ {label} · {summary}")
    try:
        await asyncio.to_thread(expire_offers)
    except Exception:
        LOGGER.exception("Expiration des offres Fantasy indisponible")
    return lines
