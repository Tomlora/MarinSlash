"""Échanges 1 contre 1. Toutes les mutations utilisent le verrou de la ligue."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text

from .calendar import read_calendar
from .database import transaction
from .journal import record, inbox
from .service import check_view
from .lineups import _entries, ensure_open
from .models import RosterEntry, RosterSlot
from .roster import RosterValidationError, choose_initial_roster, validate_final_roster
from .service import FantasyServiceError, _current_season_row, _league_row, _manager_rows


@dataclass(frozen=True)
class Offer:
    id: int
    offered: str
    requested: str
    deadline: datetime

    def details(self, league_id, sender, recipient):
        return (
            f"**Fantasy nº {league_id} · Offre nº {self.id}**\n"
            f"<@{sender}> donne **{self.offered}** ↔ <@{recipient}> donne **{self.requested}**\n"
            f"Expire <t:{int(self.deadline.timestamp())}:R>."
        )


def _key(entry):
    return (entry.player.player_id, None) if entry.player else (None, entry.team.team_id)


def _name(entry):
    return entry.player.handle if entry.player else entry.team.name


def _token(entry):
    return f"j:{entry.player.player_id}" if entry.player else f"e:{entry.team.team_id}"


def _find(entries, value):
    matches = [
        e
        for e in entries
        if value in (_key(e), _token(e))
        or (isinstance(value, str) and value.strip().casefold() == _name(e).casefold())
    ]
    if len(matches) != 1:
        raise FantasyServiceError("Choisis un seul joueur ou une seule équipe dans chaque effectif.")
    return matches[0]


def _after(entries, outgoing, incoming, unavailable):
    # Priorité aux titulaires en place. Un poste libéré peut être repris par le banc.
    result = [RosterEntry(e.slot, incoming.player, incoming.team) if e == outgoing else e for e in entries]
    try:
        validate_final_roster(result)
    except RosterValidationError:
        players = [e.player for e in entries if e.player and e != outgoing and e.slot != RosterSlot.BENCH]
        players.append(incoming.player)
        players.extend(e.player for e in entries if e.slot == RosterSlot.BENCH and e != outgoing)
        try:
            result = choose_initial_roster(players, next(e.team for e in result if e.team))
        except RosterValidationError as exc:
            raise FantasyServiceError(
                "Échange impossible. Chaque effectif doit garder les cinq postes et deux championnats titulaires."
            ) from exc
    if any(
        e.player and e.player.player_id in unavailable and e.slot != RosterSlot.BENCH and e not in entries
        for e in result
    ):
        raise FantasyServiceError("Ce changement titulariserait un joueur hors effectif.")
    return result


def _plan(conn, season, week, managers, values):
    entries, absent = {}, {}
    for manager in managers:
        entries[manager], absent[manager] = _entries(conn, season.id, manager, week.now)
    a, b = managers
    x, y = (_find(entries[m], values[m]) for m in managers)
    if bool(x.player) != bool(y.player) or _key(x) == _key(y):
        raise FantasyServiceError("Échange un joueur contre un joueur ou une équipe contre une équipe.")
    if x.player and (x.player.player_id in absent[a] or y.player.player_id in absent[b]):
        raise FantasyServiceError("Un des joueurs n’est plus actif.")
    if x.team:
        active = conn.execute(
            text("""
            SELECT count(*) FROM fantasy.pro_team WHERE id=ANY(:ids) AND active
        """),
            dict(ids=[x.team.team_id, y.team.team_id]),
        ).scalar_one()
        if active != 2:
            raise FantasyServiceError("Une des équipes n’est plus active.")
    after = {a: _after(entries[a], x, y, absent[a]), b: _after(entries[b], y, x, absent[b])}
    return x, y, entries, after


def _context(conn, league_id, guild_id, user, *, edit=False):
    league = _league_row(conn, league_id, guild_id, for_update=edit)
    if league.status != "active":
        raise FantasyServiceError("Les échanges nécessitent une ligue active après le draft.")
    managers = {r.discord_user_id: r.id for r in _manager_rows(conn, league_id)}
    if user not in managers:
        raise FantasyServiceError("Tu ne participes pas à cette Fantasy.")
    return _current_season_row(conn, league_id), managers


def _window(conn, season):
    conn.execute(text("SELECT pg_advisory_xact_lock_shared(20270116)"))
    week = read_calendar(conn, for_update=True)
    ensure_open(week, season)
    return week


def _time(conn, deadline):
    at = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    if at >= deadline:
        raise FantasyServiceError("La limite est passée. Aucun échange enregistré.")
    return at


def propose(*, league_id, guild_id, discord_user_id, recipient, offered, requested):
    with transaction() as conn:
        season, ids = _context(conn, league_id, guild_id, discord_user_id, edit=True)
        if recipient not in ids or recipient == discord_user_id:
            raise FantasyServiceError("Choisis un autre manager de cette Fantasy.")
        week = _window(conn, season)
        a, b = ids[discord_user_id], ids[recipient]
        x, y, _, _ = _plan(conn, season, week, (a, b), {a: offered, b: requested})
        duplicate = conn.execute(
            text("""
            SELECT t.id FROM fantasy.trade t
            JOIN fantasy.trade_asset x ON x.trade_id=t.id AND x.from_manager_id=:a
            JOIN fantasy.trade_asset y ON y.trade_id=t.id AND y.from_manager_id=:b
            WHERE t.season_id=:season AND t.status='pending' AND t.created_at>=:start
              AND (x.player_id=:xp OR x.team_id=:xt) AND (y.player_id=:yp OR y.team_id=:yt)
        """),
            dict(
                a=a,
                b=b,
                season=season.id,
                start=week.start,
                xp=_key(x)[0],
                xt=_key(x)[1],
                yp=_key(y)[0],
                yt=_key(y)[1],
            ),
        ).scalar()
        if duplicate:
            raise FantasyServiceError(f"Cette offre existe déjà (nº {duplicate}).")
        trade = conn.execute(
            text("""
            INSERT INTO fantasy.trade (season_id,proposer_manager_id,recipient_manager_id,created_at,sender_user,receiver_user)
            VALUES (:season,:a,:b,:at,:sender,:receiver) RETURNING id
        """),
            dict(
                season=season.id,
                a=a,
                b=b,
                sender=discord_user_id,
                receiver=recipient,
                at=_time(conn, week.deadline),
            ),
        ).scalar_one()
        conn.execute(
            text("""
            INSERT INTO fantasy.trade_asset (trade_id,from_manager_id,player_id,team_id)
            VALUES (:trade,:manager,:player,:team)
        """),
            [dict(trade=trade, manager=m, player=_key(e)[0], team=_key(e)[1]) for m, e in ((a, x), (b, y))],
        )
        _time(conn, week.deadline)
        offer = Offer(trade, _name(x), _name(y), week.deadline)
        origin = os.getenv("FANTASY_WEB_URL", "").strip().rstrip("/")
        servers = {g.strip() for g in os.getenv("FANTASY_WEB_GUILDS", "").split(",")}
        link = ""
        if origin and str(guild_id) in servers:
            link = f"\n[Voir mes offres sur le site]({origin}/ligues/{league_id}/echanges)"
        inbox(
            conn,
            season.id,
            f"offer:{trade}",
            f"{offer.details(league_id, discord_user_id, recipient)}\n"
            f"Sur le serveur d’origine, utilise `/fantasy echange accepter "
            f"league_id:{league_id} offre:{trade}` ou `/fantasy echange refuser`.{link}",
            recipient,
            expires=week.deadline,
        )
        return offer


def _transfer(conn, season, before, after, at, reason="trade"):
    """Libérer les postes concernés avant réattribution, sans toucher aux autres historiques."""
    acquired = {}
    for manager, entries in before.items():
        for entry in entries:
            if entry in after[manager]:
                continue
            player, team = _key(entry)
            args = dict(
                season=season, manager=manager, player=player, team=team, slot=entry.slot.value, at=at
            )
            row = conn.execute(
                text("""
                DELETE FROM fantasy.roster_asset
                WHERE season_id=:season AND manager_id=:manager AND slot=:slot
                  AND (player_id=:player OR team_id=:team)
                RETURNING acquired_at
            """),
                args,
            ).one_or_none()
            closed = conn.execute(
                text("""
                UPDATE fantasy.roster_history SET valid_until=:at
                WHERE season_id=:season AND manager_id=:manager AND slot=:slot AND valid_until IS NULL
                  AND (player_id=:player OR team_id=:team)
            """),
                args,
            )
            if not row or closed.rowcount != 1:
                raise FantasyServiceError("Effectif modifié entre-temps. Échange annulé.")
            acquired[manager, player, team] = row.acquired_at
    changes = []
    for manager, entries in after.items():
        for entry in entries:
            if entry not in before[manager]:
                player, team = _key(entry)
                changes.append(
                    dict(
                        season=season,
                        manager=manager,
                        player=player,
                        team=team,
                        slot=entry.slot.value,
                        at=at,
                        reason=reason,
                        role=entry.player.role.value if entry.player else None,
                        code=entry.player.competition.value if entry.player else None,
                        acquired=acquired.get((manager, player, team), at),
                    )
                )
    conn.execute(
        text("""
        INSERT INTO fantasy.roster_asset (season_id,manager_id,player_id,team_id,slot,acquired_at)
        VALUES (:season,:manager,:player,:team,:slot,:acquired)
    """),
        changes,
    )
    conn.execute(
        text("""
        INSERT INTO fantasy.roster_history
            (season_id,manager_id,player_id,team_id,slot,valid_from,reason,acquired_role,acquired_competition)
        VALUES (:season,:manager,:player,:team,:slot,:at,:reason,:role,:code)
    """),
        changes,
    )


def resolve(*, league_id, guild_id, discord_user_id, trade_id, action):
    if action not in {"accepted", "declined", "cancelled"}:
        raise FantasyServiceError("Action inconnue.")
    with transaction() as conn:
        season, ids = _context(conn, league_id, guild_id, discord_user_id, edit=True)
        t = conn.execute(
            text("""
            SELECT * FROM fantasy.trade WHERE id=:trade AND season_id=:season FOR UPDATE
        """),
            dict(trade=trade_id, season=season.id),
        ).first()
        if not t or ids[discord_user_id] != (
            t.proposer_manager_id if action == "cancelled" else t.recipient_manager_id
        ):
            raise FantasyServiceError("Offre introuvable ou action réservée à l’autre manager.")
        if t.status != "pending":
            raise FantasyServiceError("Cette offre est déjà traitée ou expirée.")
        week = _window(conn, season) if action == "accepted" else read_calendar(conn, for_update=True)
        if not week.deadline or not week.start <= t.created_at < week.deadline or week.locked:
            raise FantasyServiceError("Cette offre a expiré à la clôture de sa journée.")
        a, b = t.proposer_manager_id, t.recipient_manager_id
        rows = conn.execute(
            text("""
            SELECT from_manager_id, player_id, team_id FROM fantasy.trade_asset WHERE trade_id=:trade
        """),
            dict(trade=trade_id),
        ).all()
        values = {r.from_manager_id: (r.player_id, r.team_id) for r in rows}
        if len(rows) != 2 or set(values) != {a, b} or not {a, b} <= set(ids.values()):
            raise FantasyServiceError("Offre invalide. Seuls les échanges 1 contre 1 sont possibles.")
        if action == "accepted":
            x, y, before, after = _plan(conn, season, week, (a, b), values)
            at = _time(conn, week.deadline)
            _transfer(conn, season.id, before, after, at)
            conn.execute(
                text("DELETE FROM fantasy.lineup_plan WHERE season_id=:s AND manager_id IN (:a,:b)"),
                dict(s=season.id, a=a, b=b),
            )
            record(
                conn,
                season.id,
                t.sender_user or discord_user_id,
                "mercato",
                f"{_name(x)} ↔ {_name(y)} de <@{discord_user_id}>",
            )
            conn.execute(
                text("""
                UPDATE fantasy.trade SET status='invalidated', resolved_at=:at
                WHERE season_id=:season AND status='pending' AND id<>:trade AND id IN (
                    SELECT trade_id FROM fantasy.trade_asset
                    WHERE player_id=ANY(:players) OR team_id=ANY(:teams)
                )
            """),
                dict(
                    at=at,
                    season=season.id,
                    trade=trade_id,
                    players=[e.player.player_id for e in (x, y) if e.player],
                    teams=[e.team.team_id for e in (x, y) if e.team],
                ),
            )
        conn.execute(
            text("""
            UPDATE fantasy.trade SET status=:action, resolved_at=clock_timestamp() WHERE id=:trade
        """),
            dict(action=action, trade=trade_id),
        )
        outcome = {"accepted": "acceptée", "declined": "refusée", "cancelled": "annulée"}[action]
        for user in (t.sender_user, t.receiver_user):
            if user:
                inbox(conn, season.id, f"resolve:{trade_id}:{user}", f"Offre nº {trade_id} {outcome}", user)
        _time(conn, week.deadline)


def expire_offers():
    """Rattrapage après arrêt du bot. La décision revérifie aussi l'heure en direct."""
    with transaction() as conn:
        conn.execute(
            text("""
            UPDATE fantasy.trade t SET status='invalidated', resolved_at=w.locks_at
            FROM fantasy.play_week w WHERE t.status='pending'
              AND t.created_at>=w.starts_at AND t.created_at<w.ends_at
              AND w.locks_at<=clock_timestamp()
        """)
        )


def asset_choices(*, league_id, guild_id, discord_user_id, owner, search):
    with transaction() as conn:
        season, ids = _context(conn, league_id, guild_id, discord_user_id)
        if owner not in ids:
            return []
        rows = conn.execute(
            text("""
            SELECT a.player_id, a.team_id, coalesce(p.handle,t.name) AS name,
                   coalesce(dp.draft_role,p.role,'Équipe') AS role
            FROM fantasy.roster_asset a
            JOIN fantasy.draft d ON d.season_id=a.season_id
            LEFT JOIN fantasy.draft_pick dp ON dp.draft_id=d.id AND dp.player_id=a.player_id
            LEFT JOIN fantasy.pro_player p ON p.id=a.player_id
            LEFT JOIN fantasy.pro_team t ON t.id=a.team_id
            WHERE a.season_id=:season AND a.manager_id=:manager AND (:mine OR p.active OR t.active)
            ORDER BY name
        """),
            dict(season=season.id, manager=ids[owner], mine=owner == discord_user_id),
        )
        return [
            {
                "name": f"{r.name} · {r.role}"[:100],
                "value": f"j:{r.player_id}" if r.player_id else f"e:{r.team_id}",
            }
            for r in rows
            if search.casefold() in f"{r.name} {r.role}".casefold()
        ]


def list_trades(*, league_id, guild_id, discord_user_id, history=False, page=1):
    with transaction() as conn:
        check_view(conn, _league_row(conn, league_id, guild_id), discord_user_id)
        season = _current_season_row(conn, league_id)
        return conn.execute(
            text("""
            SELECT t.id, coalesce(t.sender_user,a.discord_user_id) AS sender, coalesce(t.receiver_user,b.discord_user_id) AS recipient,
                   coalesce(px.handle,tx.name) AS offered, coalesce(py.handle,ty.name) AS requested,
                   w.locks_at, t.resolved_at
            FROM fantasy.trade t
            JOIN fantasy.manager a ON a.id=t.proposer_manager_id
            JOIN fantasy.manager b ON b.id=t.recipient_manager_id
            JOIN fantasy.trade_asset x ON x.trade_id=t.id AND x.from_manager_id=a.id
            JOIN fantasy.trade_asset y ON y.trade_id=t.id AND y.from_manager_id=b.id
            LEFT JOIN fantasy.pro_player px ON px.id=x.player_id
            LEFT JOIN fantasy.pro_player py ON py.id=y.player_id
            LEFT JOIN fantasy.pro_team tx ON tx.id=x.team_id
            LEFT JOIN fantasy.pro_team ty ON ty.id=y.team_id
            JOIN fantasy.play_week w ON t.created_at>=w.starts_at AND t.created_at<w.ends_at
            WHERE t.season_id=:season AND (
                (:history AND t.status='accepted') OR
                (NOT :history AND t.status='pending' AND w.locks_at>clock_timestamp()
                 AND :user IN (a.discord_user_id,b.discord_user_id))
            )
            ORDER BY t.resolved_at DESC, t.id DESC LIMIT 10 OFFSET :offset
        """),
            dict(season=season.id, history=history, user=discord_user_id, offset=(page - 1) * 10),
        ).all()
