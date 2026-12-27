"""Agents libres, sans budget ni file d'attente. La première transaction valide gagne."""

from __future__ import annotations

from sqlalchemy import text

from .database import transaction
from .journal import record
from .lineups import _entries
from .models import Competition, PlayerAsset, PlayerRole, RosterEntry, RosterSlot, TeamAsset
from .roster import RosterValidationError, validate_final_roster
from .service import FantasyServiceError
from .trades import _context, _find, _key, _name, _time, _transfer, _window


def _pool(conn, season, role="", code="", query=""):
    return conn.execute(
        text("""
        WITH free AS (
            SELECT 'j:'||p.id AS token,p.id,p.handle AS name,p.role,t.competition_code AS code,
                   t.name AS team,p.substitute
            FROM fantasy.pro_player p JOIN fantasy.pro_player_team_history h
              ON h.player_id=p.id AND h.valid_until IS NULL
            JOIN fantasy.pro_team t ON t.id=h.team_id AND t.active
            WHERE p.active AND NOT EXISTS (SELECT FROM fantasy.roster_asset a
                WHERE a.season_id=:season AND a.player_id=p.id)
            UNION ALL
            SELECT 'e:'||t.id,t.id,t.name,'TEAM',t.competition_code,'',false FROM fantasy.pro_team t
            WHERE t.active AND NOT EXISTS (SELECT FROM fantasy.roster_asset a
                WHERE a.season_id=:season AND a.team_id=t.id)
        )
        SELECT * FROM free WHERE (:role='' OR role=:role) AND (:code='' OR code=:code)
        AND position(lower(:query) in lower(name||' '||team||' '||role||' '||code))>0
        ORDER BY substitute, role, code, name, token
    """),
        dict(season=season, role=role, code=code, query=query),
    ).all()


def market(*, guild_id, league_id, discord_user_id, role="", code="", query=""):
    with transaction() as conn:
        season, _ = _context(conn, league_id, guild_id, discord_user_id)
        return _pool(conn, season.id, role, code, query)


def claim(*, guild_id, league_id, discord_user_id, release, recruit):
    with transaction() as conn:
        season, users = _context(conn, league_id, guild_id, discord_user_id, edit=True)
        week = _window(conn, season)
        manager = users[discord_user_id]
        entries, _ = _entries(conn, season.id, manager, week.now)
        out = _find(entries, release)
        choices = [
            p
            for p in _pool(conn, season.id)
            if p.token == recruit or p.name.casefold() == recruit.strip().casefold()
        ]
        if len(choices) != 1:
            raise FantasyServiceError("Choix indisponible ou ambigu. Actualise le marché.")
        item = choices[0]
        if (item.role == "TEAM") != bool(out.team):
            raise FantasyServiceError("Remplace un joueur par un joueur ou une équipe par une équipe.")
        if out.team:
            new = RosterEntry(RosterSlot.TEAM, team=TeamAsset(item.id, item.name, Competition(item.code)))
        else:
            new = RosterEntry(
                out.slot, PlayerAsset(item.id, item.name, PlayerRole(item.role), Competition(item.code))
            )
        result = [new if e == out else e for e in entries]
        try:
            validate_final_roster(result)
        except RosterValidationError as exc:
            raise FantasyServiceError(
                "Le recrutement doit conserver le poste et deux championnats titulaires."
            ) from exc
        at = _time(conn, week.deadline)
        _transfer(conn, season.id, {manager: entries}, {manager: result}, at, reason="market")
        conn.execute(
            text("DELETE FROM fantasy.lineup_plan WHERE season_id=:s AND manager_id=:m"),
            dict(s=season.id, m=manager),
        )
        player, team = _key(out)
        conn.execute(
            text("""
            UPDATE fantasy.trade SET status='invalidated', resolved_at=:at
            WHERE season_id=:season AND status='pending' AND id IN (
                SELECT trade_id FROM fantasy.trade_asset WHERE player_id=:player OR team_id=:team)
        """),
            dict(at=at, season=season.id, player=player, team=team),
        )
        _time(conn, week.deadline)
        record(
            conn,
            season.id,
            discord_user_id,
            "mercato",
            f"Libération de {_name(out)} → recrutement de {item.name}",
        )
        return f"**{_name(out)}** libéré · **{item.name}** rejoint ton effectif ({out.slot.value})."
