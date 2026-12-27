"""Programmation de la draft et préparation de la semaine suivante."""

import json
import logging
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import text
from .calendar import read_calendar
from .database import transaction
from .display import stamp
from .draft import manager_for_pick
from .journal import announce, record
from .lineups import _entries, _swap, replace_starters, ensure_open
from .management import owner
from .models import RosterSlot
from .service import (
    FantasyServiceError,
    _current_season_row,
    _league_row,
    _manager_rows,
    _resolve_player,
    _resolve_team,
    draft_destination,
    member_id,
    start_draft,
)

LOGGER = logging.getLogger(__name__)


def schedule(*, league_id, guild_id, discord_user_id, date, seconds=120, channel=None, platform="discord"):
    at = None
    if date.casefold() != "annuler":
        try:
            local = datetime.strptime(date.strip(), "%d/%m/%Y %H:%M").replace(tzinfo=ZoneInfo("Europe/Paris"))
        except ValueError as exc:
            raise FantasyServiceError("Format attendu · 15/01/2027 20:30, heure de Paris.") from exc
        if local.utcoffset() != local.replace(fold=1).utcoffset():
            raise FantasyServiceError("Heure ambiguë ou inexistante au changement d’heure.")
        at = local.astimezone(timezone.utc)
    else:
        platform, seconds = "discord", 120
    destination = draft_destination(platform, league_id)
    with transaction() as conn:
        league = owner(conn, league_id, guild_id, discord_user_id)
        if league.status != "registration":
            raise FantasyServiceError("La draft doit être en phase d’inscription.")
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        if at and (at <= now or not 30 <= seconds <= 1800):
            raise FantasyServiceError("Choisis un horaire futur et un délai entre 30 et 1 800 secondes.")
        season = _current_season_row(conn, league_id)
        conn.execute(
            text("""UPDATE fantasy.league SET draft_at=:at,draft_seconds=:delay,draft_platform=:platform,
            channel_id=CASE WHEN announcements_enabled THEN coalesce(channel_id,CASE WHEN invite_digest IS NULL THEN CAST(:channel AS bigint) END) END WHERE id=:id"""),
            dict(at=at, delay=seconds, id=league_id, channel=channel, platform=platform),
        )
        conn.execute(
            text("""DELETE FROM fantasy.notice WHERE season_id=:s AND event_key LIKE 'invite:%'
                        AND delivered_at IS NULL"""),
            dict(s=season.id),
        )
        league = _league_row(conn, league_id, guild_id)
        body = (
            f"Draft prévue {stamp(at)} {destination} · {seconds} s par choix."
            if at else "Programmation retirée."
        )
        announce(conn, league, season, f"invite:{now.timestamp()}", body, at or now + timedelta(days=1))
        if at:
            for manager in _manager_rows(conn, league_id):
                invite(conn, league, season, manager.discord_user_id, issued_at=now)
        return body


def invite(conn, league, season, user, *, issued_at=None):
    if league.draft_at:
        destination = draft_destination(league.draft_platform, league.id)
        # Une nouvelle invitation reste nécessaire si seule l’interface a changé.
        key_time = issued_at or league.draft_at
        announce(
            conn,
            league,
            season,
            f"invite:{key_time.timestamp()}:{user}",
            f"🐍 **{league.name}** · draft {stamp(league.draft_at)} {destination}. "
            "Prépare tes choix avec `/fantasy club favoris`.",
            league.draft_at,
            user,
        )


def preference(*, league_id, guild_id, discord_user_id, action="liste", name=None, kind="player"):
    with transaction() as conn:
        league = _league_row(conn, league_id, guild_id, for_update=True)
        mid = member_id(conn, league_id, discord_user_id)
        if league.status not in {"registration", "draft"}:
            raise FantasyServiceError("Préférences disponibles avant et pendant la draft.")
        args = dict(s=_current_season_row(conn, league_id).id, m=mid, k=kind, n=name)
        if action in ("retirer", "vider"):
            conn.execute(
                text("""DELETE FROM fantasy.preference WHERE season_id=:s AND manager_id=:m
              AND (:all OR (kind=:k AND lower(name)=lower(:n)))"""),
                dict(args, all=action == "vider"),
            )
        elif action == "ajouter":
            if not name:
                raise FantasyServiceError("Indique un joueur ou une équipe.")
            args["n"] = (
                _resolve_player(conn, name).handle if kind == "player" else _resolve_team(conn, name).name
            )
            if (
                conn.execute(
                    text("SELECT count(*) FROM fantasy.preference WHERE season_id=:s AND manager_id=:m"), args
                ).scalar()
                >= 15
            ):
                raise FantasyServiceError("15 favoris maximum. Retire un choix.")
            conn.execute(
                text("""INSERT INTO fantasy.preference (season_id,manager_id,kind,name)
                      VALUES (:s,:m,:k,:n) ON CONFLICT DO NOTHING"""),
                args,
            )
        if action in {"ajouter", "retirer", "vider"} and league.status == "draft":
            # La ligue est verrouillée. En cas d'expiration pendant l'écriture,
            # annuler la modification avant que l'automate lise les favoris.
            due_pick = conn.execute(
                text("""SELECT 1 + (SELECT count(*) FROM fantasy.draft_pick WHERE draft_id=d.id)
                        FROM fantasy.draft d WHERE season_id=:s AND status='active'
                        AND NOT paused AND pick_deadline<=clock_timestamp()"""),
                args,
            ).scalar()
            if due_pick:
                order = [m.id for m in _manager_rows(conn, league_id)]
                if manager_for_pick(order, due_pick) == mid:
                    raise FantasyServiceError("Temps écoulé. Modifie tes favoris après le choix automatique.")
        rows = conn.execute(
            text("SELECT kind,name FROM fantasy.preference WHERE season_id=:s AND manager_id=:m ORDER BY id"),
            args,
        )
        lines = [
            f"{i}. {r.name} · {'joueur' if r.kind == 'player' else 'équipe'}" for i, r in enumerate(rows, 1)
        ]
        return (
            "**Mes choix automatiques · par priorité**\n"
            + ("\n".join(lines) or "Liste vide.")
            + "\nLes choix indisponibles ou invalides sont ignorés."
        )


def launch_due():
    with transaction() as conn:
        due = conn.execute(
            text("""SELECT id,guild_id,owner_discord_id,draft_at FROM fantasy.league
            WHERE status='registration' AND draft_at<=clock_timestamp()""")
        ).all()
    for row in due:
        try:
            start_draft(
                league_id=row.id,
                guild_id=row.guild_id,
                requester_discord_id=row.owner_discord_id,
                scheduled=row.draft_at,
            )
        except FantasyServiceError as exc:
            with transaction() as conn:
                league = _league_row(conn, row.id, row.guild_id, for_update=True)
                if (
                    league.draft_at != row.draft_at
                    or league.owner_discord_id != row.owner_discord_id
                    or league.status != "registration"
                ):
                    continue
                season = _current_season_row(conn, row.id)
                conn.execute(
                    text("""UPDATE fantasy.league SET draft_at=NULL,draft_platform='discord',draft_seconds=120
                            WHERE id=:id"""),
                    dict(id=row.id),
                )
                announce(
                    conn,
                    league,
                    season,
                    f"defer:{row.draft_at.timestamp()}",
                    f"Draft reportée · {exc} Le propriétaire peut la reprogrammer.",
                    row.draft_at + timedelta(days=7),
                )
        except Exception:
            LOGGER.exception("Démarrage de la draft %s", row.id)


def _preview(entries, players, unavailable):
    _, swaps = replace_starters(entries, players, unavailable)
    return swaps


def plan(*, guild_id, league_id, discord_user_id, name=None, clear=False):
    with transaction() as conn:
        league = _league_row(conn, league_id, guild_id, for_update=True)
        manager = member_id(conn, league_id, discord_user_id)
        season = _current_season_row(conn, league_id)
        week = read_calendar(conn, for_update=True)
        if league.status != "active" or not week.locked:
            raise FantasyServiceError(
                "Plan disponible pendant le verrouillage. Utilise /fantasy remplacer en semaine ouverte."
            )
        args = dict(m=manager, s=season.id, at=week.end)
        if clear:
            conn.execute(text("DELETE FROM fantasy.lineup_plan WHERE season_id=:s AND manager_id=:m"), args)
            return "Plan effacé."
        players = (
            conn.execute(
                text("""SELECT players FROM fantasy.lineup_plan WHERE season_id=:s
            AND manager_id=:m AND starts_at=:at"""),
                args,
            ).scalar()
            or {}
        )
        entries, unavailable = _entries(conn, season.id, manager, week.now)
        if name:
            choices = [
                e.player
                for e in entries
                if e.slot == RosterSlot.BENCH and e.player.handle.casefold() == name.strip().casefold()
            ]
            if len(choices) != 1:
                raise FantasyServiceError("Indique un joueur du banc.")
            players[choices[0].role.value] = choices[0].player_id
        swaps = _preview(entries, players, unavailable)
        if name:
            conn.execute(
                text("""INSERT INTO fantasy.lineup_plan (season_id,manager_id,starts_at,players)
                VALUES (:s,:m,:at,CAST(:players AS jsonb)) ON CONFLICT (season_id,manager_id)
                DO UPDATE SET starts_at=EXCLUDED.starts_at,players=EXCLUDED.players"""),
                dict(args, players=json.dumps(players)),
            )
        return f"**Plan pour le {stamp(week.end)}**\n" + (
            "\n".join(f"{o.role.value} · {o.handle} → {n.handle}" for o, n in swaps)
            or "Aucun changement prévu."
        )


def apply_plan(row):
    with transaction() as conn:
        league = _league_row(conn, row.league_id, row.guild_id, for_update=True)
        if league.status != "active":
            return
        args = dict(m=row.manager_id, s=row.season_id)
        plan = conn.execute(
            text("""SELECT * FROM fantasy.lineup_plan WHERE manager_id=:m AND season_id=:s
                    AND starts_at<=clock_timestamp() FOR UPDATE"""),
            args,
        ).first()
        if not plan:
            return
        season = _current_season_row(conn, league.id)
        if season.id != row.season_id:
            return
        conn.execute(text("SELECT pg_advisory_xact_lock_shared(20270116)"))
        week = read_calendar(conn, for_update=True)
        if (
            week.start == plan.starts_at
            and not week.locked
            and (week.stale or not week.matches or not week.deadline)
        ):
            return
        try:
            if plan.starts_at != week.start:
                raise FantasyServiceError("Semaine dépassée.")
            ensure_open(week, season)
            entries, unavailable = _entries(conn, season.id, row.manager_id, week.now)
            swaps = _preview(entries, plan.players, unavailable)
            with conn.begin_nested():
                # Un verrouillage avancé a posteriori doit voir tout le plan ou aucun changement.
                at = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                for old, new in swaps:
                    _swap(conn, season.id, row.manager_id, old, new, week.deadline, at=at)
                if conn.execute(text("SELECT clock_timestamp()")).scalar_one() >= week.deadline:
                    raise FantasyServiceError("Limite atteinte.")
            msg = "Plan appliqué · " + ", ".join(f"{a.handle} → {b.handle}" for a, b in swaps)
            record(conn, season.id, row.discord_user_id, "mercato", msg)
        except FantasyServiceError as exc:
            msg = f"Plan annulé · {exc}"
        conn.execute(text("DELETE FROM fantasy.lineup_plan WHERE manager_id=:m AND season_id=:s"), args)
        announce(
            conn,
            league,
            season,
            f"plan:{row.manager_id}:{plan.starts_at.timestamp()}",
            msg,
            week.now + timedelta(days=2),
            row.discord_user_id,
        )


def apply_due():
    with transaction() as conn:
        rows = conn.execute(
            text("""SELECT p.manager_id,p.season_id,m.discord_user_id,l.id AS league_id,l.guild_id
            FROM fantasy.lineup_plan p JOIN fantasy.manager m ON p.manager_id=m.id
            JOIN fantasy.league l ON l.id=m.league_id JOIN fantasy.season s ON s.id=p.season_id
            WHERE l.status='active' AND s.ends_at IS NULL AND p.starts_at<=clock_timestamp()""")
        ).all()
    for row in rows:
        try:
            apply_plan(row)
        except Exception:
            LOGGER.exception("Plan Fantasy %s", row.manager_id)
