from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import text

from .database import transaction
from .models import Competition, PlayerRole
from .providers.base import PlayerProvider, ProviderPlayer, ProviderTeam
from .providers.leaguepedia import TEAM_COUNTS


SYNC_COMPETITIONS = (Competition.LEC, Competition.LCS, Competition.LFL)


class FantasySyncError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlayerPoolSyncResult:
    teams_seen: int
    players_seen: int
    histories_opened: int
    histories_closed: int
    teams_deactivated: int
    players_deactivated: int


def _validate_snapshot(
    teams: list[ProviderTeam], players: list[ProviderPlayer]
) -> None:
    team_counts = Counter(team.competition for team in teams)
    player_counts = Counter(player.competition for player in players)

    problems: list[str] = []
    for competition in SYNC_COMPETITIONS:
        if team_counts[competition] < TEAM_COUNTS[competition]:
            problems.append(
                f"{competition.value}: {team_counts[competition]} équipes"
            )
        if player_counts[competition] < TEAM_COUNTS[competition] * len(PlayerRole):
            problems.append(
                f"{competition.value}: {player_counts[competition]} joueurs"
            )

    if len({(t.competition, t.external_id) for t in teams}) != len(teams):
        problems.append("équipes en double")
    if len({p.external_id for p in players}) != len(players):
        problems.append("joueurs en double")
    roles = {(p.competition, p.team_external_id, p.role) for p in players}
    if any((t.competition, t.external_id, role) not in roles for t in teams for role in PlayerRole):
        problems.append("postes manquants")
    if problems:
        raise FantasySyncError(
            "Effectifs en attente ("
            + "; ".join(problems)
            + ")."
        )

    team_keys = {(team.competition, team.external_id) for team in teams}
    orphan_players = [
        player.handle
        for player in players
        if (player.competition, player.team_external_id) not in team_keys
    ]
    if orphan_players:
        raise FantasySyncError(
            "Certains joueurs n’ont pas d’équipe importée. Derniers effectifs conservés."
        )


async def sync_player_pool(provider: PlayerProvider) -> PlayerPoolSyncResult:
    """Synchronise équipes, joueurs et tenures actuelles de LEC/LCS/LFL.

    Le provider est lu entièrement avant toute écriture. Un snapshot trop petit
    ou incohérent provoque un abort avant la transaction, ce qui évite de
    désactiver des joueurs à cause d'une réponse externe partielle.
    """

    teams = list(await provider.fetch_teams(SYNC_COMPETITIONS))
    players = list(await provider.fetch_players(SYNC_COMPETITIONS))
    _validate_snapshot(teams, players)

    return await asyncio.to_thread(_save_pool, teams, players)


def _save_pool(teams, players) -> PlayerPoolSyncResult:
    # Each batch is a single round trip, even with 16 LFL teams and substitutes.
    params = {
        "teams": json.dumps([dict(code=t.competition.value, ref=t.external_id, name=t.name,
                                 short_name=t.short_name) for t in teams]),
        "players": json.dumps([dict(code=p.competition.value, ref=p.external_id, handle=p.handle,
                                    role=p.role.value, team=p.team_external_id, sub=p.substitute) for p in players]),
    }
    with transaction() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(20270116)"))
        conn.execute(text("""
            CREATE TEMP TABLE incoming_teams ON COMMIT DROP AS
            SELECT * FROM jsonb_to_recordset(CAST(:teams AS jsonb))
                AS t(code text, ref text, name text, short_name text)
        """), params)
        conn.execute(text("""
            CREATE TEMP TABLE incoming_players ON COMMIT DROP AS
            SELECT * FROM jsonb_to_recordset(CAST(:players AS jsonb))
                AS p(code text, ref text, handle text, role text, team text, sub boolean)
        """), params)
        conn.execute(text("""
            INSERT INTO fantasy.pro_team (competition_code, external_id, name, short_name, active, updated_at)
            SELECT code, ref, name, short_name, TRUE, now() FROM incoming_teams
            ON CONFLICT (competition_code,external_id) DO UPDATE SET
                name=EXCLUDED.name, short_name=EXCLUDED.short_name, active=TRUE, updated_at=now()
        """))
        teams_deactivated = conn.execute(text("""
            UPDATE fantasy.pro_team t SET active=FALSE, updated_at=now()
            WHERE t.active AND t.competition_code IN ('LEC','LCS','LFL')
              AND NOT EXISTS (SELECT FROM incoming_teams i WHERE i.ref=t.external_id AND i.code=t.competition_code)
        """)).rowcount
        conn.execute(text("""
            INSERT INTO fantasy.pro_player (external_id, handle, role, active, updated_at, substitute)
            SELECT ref, handle, role, TRUE, now(), sub FROM incoming_players
            ON CONFLICT (external_id) DO UPDATE SET
                handle=EXCLUDED.handle, role=EXCLUDED.role, substitute=EXCLUDED.substitute, active=TRUE, updated_at=now()
        """))
        conn.execute(text("""
            CREATE TEMP TABLE incoming_history ON COMMIT DROP AS
            SELECT p.id AS player_id, t.id AS team_id
            FROM incoming_players i JOIN fantasy.pro_player p ON p.external_id=i.ref
            JOIN fantasy.pro_team t ON t.competition_code=i.code AND t.external_id=i.team
        """))
        histories_closed = conn.execute(text("""
            UPDATE fantasy.pro_player_team_history h SET valid_until=now()
            WHERE h.valid_until IS NULL AND NOT EXISTS (
                SELECT FROM incoming_history i WHERE i.player_id=h.player_id AND i.team_id=h.team_id
            )
        """)).rowcount
        histories_opened = conn.execute(text("""
            INSERT INTO fantasy.pro_player_team_history (player_id,team_id,valid_from)
            SELECT i.player_id,i.team_id,now() FROM incoming_history i WHERE NOT EXISTS (
                SELECT FROM fantasy.pro_player_team_history h
                WHERE h.player_id=i.player_id AND h.team_id=i.team_id AND h.valid_until IS NULL
            )
        """)).rowcount
        players_deactivated = conn.execute(text("""
            UPDATE fantasy.pro_player p SET active=FALSE,updated_at=now()
            WHERE active AND NOT EXISTS (SELECT FROM incoming_history i WHERE i.player_id=p.id)
        """)).rowcount
    return PlayerPoolSyncResult(len(teams), len(players), histories_opened, histories_closed,
                                teams_deactivated, players_deactivated)
