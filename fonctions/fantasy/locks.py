"""Une seule échéance pour les trois championnats et tous les postes."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from .models import Competition


PARIS_TIMEZONE = "Europe/Paris"
LOCKABLE_STATUSES = {"scheduled", "live", "completed"}
YEAR = 2027


def week_bounds(at: datetime) -> tuple[datetime, datetime]:
    """Lundi 09 h à Paris, pour inclure les LCS du dimanche soir américain."""
    if at.tzinfo is None:
        raise ValueError("Une date avec fuseau horaire est nécessaire.")
    local = at.astimezone(ZoneInfo(PARIS_TIMEZONE))
    start = local.replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=local.weekday())
    if local < start:
        start -= timedelta(days=7)
    return start.astimezone(timezone.utc), (start + timedelta(days=7)).astimezone(timezone.utc)


@dataclass(frozen=True)
class ScheduledMatch:
    competition: Competition
    scheduled_at: datetime
    status: str = "scheduled"


def locked_competitions(
    matches: Iterable[ScheduledMatch], now: datetime | None = None,
) -> set[Competition]:
    now = now or datetime.now(timezone.utc)
    start, end = week_bounds(now)
    for match in matches:
        if match.status not in LOCKABLE_STATUSES:
            continue
        if match.scheduled_at.tzinfo is None:
            raise ValueError("Une date avec fuseau horaire est nécessaire.")
        if start <= match.scheduled_at < end and (
            match.scheduled_at <= now or match.status in {"live", "completed"}
        ):
            return set(Competition)
    return set()


def ensure_competition_unlocked(
    competition: Competition, matches: Iterable[ScheduledMatch], now: datetime | None = None,
) -> None:
    if competition in locked_competitions(matches, now=now):
        raise ValueError("Composition verrouillée pour les trois championnats cette semaine.")
