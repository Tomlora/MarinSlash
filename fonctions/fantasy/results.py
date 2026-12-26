"""Enregistrement atomique d'une manche complète, rejouable après redémarrage."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from .calendar import advance_deadline
from .database import transaction
from .providers.base import ProviderGame
from .providers.leaguepedia import ROLE_MAP
from .sync import FantasySyncError


def _save_game(conn, game: ProviderGame) -> bool:
    match = conn.execute(
        text("""
        SELECT id, scheduled_at_utc FROM fantasy.match_schedule
        WHERE external_id=:key AND competition_code=:code AND status IN ('live','completed')
    """),
        {"key": game.schedule_external_id, "code": game.competition.value},
    ).first()
    if not match or not game.started_at or len(game.player_stats) != 10 or len(game.team_stats) != 2:
        raise FantasySyncError("Manche incomplète ou sans série correspondante.")
    if not game.game_number or game.game_number < 1 or not game.external_game_id:
        raise FantasySyncError("Numéro ou identifiant de manche invalide.")
    # Un import manuel et un import Leaguepedia peuvent désigner la même manche.
    if conn.execute(
        text("SELECT 1 FROM fantasy.game WHERE schedule_id=:s AND game_number=:n"),
        dict(s=match.id, n=game.game_number),
    ).scalar():
        return False
    # L'heure réelle peut précéder l'horaire annoncé. Toute la série reste dans sa semaine.
    advance_deadline(conn, match.scheduled_at_utc, min(match.scheduled_at_utc, game.started_at))
    game_id = conn.execute(
        text("""
        INSERT INTO fantasy.game (external_game_id, schedule_id, competition_code, game_number,
                                  started_at, ended_at, duration_seconds, source)
        VALUES (:key,:match,:code,:num,:start,:end,:duration,:source)
        ON CONFLICT (external_game_id) DO NOTHING RETURNING id
    """),
        dict(
            key=game.external_game_id,
            match=match.id,
            code=game.competition.value,
            num=game.game_number,
            start=game.started_at,
            end=game.ended_at,
            duration=game.duration_seconds,
            source=game.source,
        ),
    ).scalar()
    if game_id is None:
        return False

    # Les remplaçants hors pool peuvent apparaître dans les statistiques sans
    # devenir automatiquement éligibles au draft.
    teams = {}
    for t in game.team_stats:
        teams[t.team_external_id] = conn.execute(
            text("""
            INSERT INTO fantasy.pro_team AS t (external_id, name, competition_code, active)
            VALUES (:key,:key,:code,FALSE)
            ON CONFLICT (competition_code,external_id) DO UPDATE SET external_id=t.external_id
            RETURNING id
        """),
            dict(key=t.team_external_id, code=game.competition.value),
        ).scalar_one()
    conn.execute(
        text("UPDATE fantasy.game SET winner_team_id=:winner WHERE id=:id"),
        dict(id=game_id, winner=teams[game.winner_team_external_id]),
    )
    conn.execute(
        text("""
        INSERT INTO fantasy.team_game_stats (game_id,team_id,won,barons,dragons,towers,first_blood)
        VALUES (:game,:team,:won,:barons,:dragons,:towers,:first)
    """),
        [
            dict(
                game=game_id,
                team=teams[t.team_external_id],
                won=t.won,
                barons=t.barons,
                dragons=t.dragons,
                towers=t.towers,
                first=t.first_blood,
            )
            for t in game.team_stats
        ],
    )

    players = dict(
        conn.execute(
            text("""
        SELECT external_id,id FROM fantasy.pro_player WHERE external_id=ANY(:ids)
    """),
            {"ids": [p.player_external_id for p in game.player_stats]},
        ).all()
    )
    for p in game.player_stats:
        if p.player_external_id not in players:
            role = ROLE_MAP.get(p.raw.get("role", "").lower())
            if not role:
                raise FantasySyncError("Poste d'un remplaçant inconnu.")
            players[p.player_external_id] = conn.execute(
                text("""
                INSERT INTO fantasy.pro_player (external_id,handle,role,active)
                VALUES (:key,:key,:role,FALSE) RETURNING id
            """),
                dict(key=p.player_external_id, role=role.value),
            ).scalar_one()
    conn.execute(
        text("""
        INSERT INTO fantasy.player_game_stats
            (game_id,player_id,team_id,kills,deaths,assists,cs,triple_kills,quadra_kills,penta_kills)
        VALUES (:game,:player,:team,:kills,:deaths,:assists,:cs,:triple,:quadra,:penta)
    """),
        [
            dict(
                game=game_id,
                player=players[p.player_external_id],
                team=teams[p.team_external_id],
                kills=p.kills,
                deaths=p.deaths,
                assists=p.assists,
                cs=p.cs,
                triple=p.triple_kills,
                quadra=p.quadra_kills,
                penta=p.penta_kills,
            )
            for p in game.player_stats
        ],
    )
    return True


def _report_issue(conn, issue):
    conn.execute(
        text("""INSERT INTO fantasy.result_issue(external_id,series,reason)
            VALUES (:key,:series,:reason) ON CONFLICT (external_id) DO UPDATE SET reason=EXCLUDED.reason"""),
        issue,
    )


def store_games(series, games, rejected=()) -> int:
    with transaction() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(20270117)"))
        conn.execute(
            text("UPDATE fantasy.match_schedule SET checked_at=now() WHERE external_id=ANY(:ids)"),
            {"ids": list(series)},
        )
        for issue in rejected:
            _report_issue(conn, issue)
        count = 0
        for game in games:
            args = dict(
                key=game.external_game_id or f"missing:{game.schedule_external_id}:{game.game_number}",
                series=game.schedule_external_id or "unknown",
            )
            try:
                with conn.begin_nested():
                    added = _save_game(conn, game)
            except (
                FantasySyncError,
                DataError,
                IntegrityError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
            ) as exc:
                reason = str(exc) if isinstance(exc, FantasySyncError) else type(exc).__name__
                _report_issue(conn, dict(args, reason=reason))
                continue
            count += int(added)
            conn.execute(text("DELETE FROM fantasy.result_issue WHERE external_id=:key"), args)
        return count
