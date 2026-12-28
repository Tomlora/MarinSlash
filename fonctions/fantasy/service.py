from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from secrets import SystemRandom, compare_digest
from hashlib import sha256
from .journal import record
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from .database import get_engine, transaction
from .draft import ROUNDS, can_still_complete_roster, manager_for_pick, remaining_picks_for_manager
from .models import Competition, PlayerAsset, PlayerRole, TeamAsset
from .roster import RosterValidationError, choose_initial_roster


class FantasyServiceError(ValueError):
    """User-facing Fantasy rule or state error."""


@dataclass(frozen=True)
class ManagerView:
    manager_id: int
    discord_user_id: int
    draft_position: Optional[int]


@dataclass(frozen=True)
class LeagueView:
    league_id: int
    name: str
    status: str
    owner_discord_id: int
    scoring_mode: str
    max_managers: int
    season_id: int
    season_name: str
    managers: tuple[ManagerView, ...]
    draft_platform: str = "discord"
    draft_at: datetime | None = None
    draft_seconds: int = 120


@dataclass(frozen=True)
class PickView:
    overall_pick: int
    round_number: int
    manager_id: int
    discord_user_id: int
    asset_type: str
    asset_name: str


@dataclass(frozen=True)
class DraftBoardView:
    league: LeagueView
    draft_id: Optional[int]
    draft_status: str
    total_picks: int
    completed_picks: int
    next_manager: Optional[ManagerView]
    picks: tuple[PickView, ...]
    deadline: object = None
    paused: bool = False


@dataclass(frozen=True)
class PickResult:
    pick: PickView
    draft_completed: bool


def _clean_name(value: str, field: str, max_length: int = 80) -> str:
    value = " ".join(str(value or "").split())
    if not value:
        raise FantasyServiceError(f"{field} ne peut pas être vide.")
    if len(value) > max_length:
        raise FantasyServiceError(f"{field} est limité à {max_length} caractères.")
    return value


def _league_row(connection: Connection, league_id: int, guild_id: int, *, for_update: bool = False):
    suffix = " FOR UPDATE" if for_update else ""
    row = connection.execute(
        text(
            """
            SELECT id, guild_id, name, owner_discord_id, status, scoring_mode, max_managers,
                   channel_id, invite_digest, draft_at, draft_seconds, draft_platform, announcements_enabled
            FROM fantasy.league
            WHERE id = :league_id AND guild_id = :guild_id
            """
            + suffix
        ),
        {"league_id": league_id, "guild_id": guild_id},
    ).first()
    if row is None:
        raise FantasyServiceError("Fantasy introuvable sur ce serveur.")
    return row


def member_id(conn, league_id, user):
    mid = conn.execute(
        text("""SELECT id FROM fantasy.manager WHERE league_id=:league
                    AND discord_user_id=:user AND enrolled"""),
        dict(league=league_id, user=user),
    ).scalar()
    if not mid:
        raise FantasyServiceError("Tu ne participes pas à cette Fantasy.")
    return mid


def check_view(conn, league, user):
    if league.invite_digest and user is not None:
        member_id(conn, league.id, user)


def invite_hash(code):
    return sha256(code.strip().encode()).hexdigest() if code else None


def _current_season_row(connection: Connection, league_id: int):
    row = connection.execute(
        text(
            """
            SELECT id, name, scoring_rule_version, starts_at, ends_at
            FROM fantasy.season
            WHERE league_id = :league_id
            ORDER BY id DESC
            LIMIT 1
            """
        ),
        {"league_id": league_id},
    ).first()
    if row is None:
        raise FantasyServiceError("Aucune saison n'est configurée pour cette Fantasy.")
    return row


def _manager_rows(connection: Connection, league_id: int, *, for_update: bool = False):
    suffix = " FOR UPDATE" if for_update else ""
    return connection.execute(
        text(
            """
            SELECT id, discord_user_id, draft_position, joined_at
            FROM fantasy.manager
            WHERE league_id = :league_id AND enrolled
            ORDER BY draft_position NULLS LAST, joined_at, id
            """
            + suffix
        ),
        {"league_id": league_id},
    ).all()


def _manager_views(rows) -> tuple[ManagerView, ...]:
    return tuple(
        ManagerView(
            manager_id=int(row.id),
            discord_user_id=int(row.discord_user_id),
            draft_position=int(row.draft_position) if row.draft_position is not None else None,
        )
        for row in rows
    )


def create_league(
    *,
    guild_id: int,
    owner_discord_id: int,
    name: str,
    season_name: str = "Saison 2027",
    max_managers: int = 8,
    scoring_mode: str = "classic_sum",
    invite=None,
) -> LeagueView:
    name = _clean_name(name, "Le nom de la Fantasy")
    season_name = _clean_name(season_name, "Le nom de la saison")
    if not 2 <= int(max_managers) <= 8:
        raise FantasyServiceError("Une Fantasy doit accepter entre 2 et 8 managers.")
    if scoring_mode not in {"classic_sum", "normalized"}:
        raise FantasyServiceError("Mode de scoring inconnu.")

    try:
        with transaction() as connection:
            league = connection.execute(
                text(
                    """
                    INSERT INTO fantasy.league
                        (guild_id, name, owner_discord_id, scoring_mode, max_managers,invite_digest)
                    VALUES
                        (:guild_id, :name, :owner_discord_id, :scoring_mode, :max_managers,:invite)
                    RETURNING id
                    """
                ),
                {
                    "guild_id": guild_id,
                    "name": name,
                    "owner_discord_id": owner_discord_id,
                    "scoring_mode": scoring_mode,
                    "max_managers": max_managers,
                    "invite": invite_hash(invite),
                },
            ).one()
            league_id = int(league.id)
            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.season (league_id, name)
                    VALUES (:league_id, :season_name)
                    """
                ),
                {"league_id": league_id, "season_name": season_name},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.manager (league_id, discord_user_id)
                    VALUES (:league_id, :discord_user_id)
                    """
                ),
                {"league_id": league_id, "discord_user_id": owner_discord_id},
            )
            record(
                connection,
                _current_season_row(connection, league_id).id,
                owner_discord_id,
                "managers",
                "Création de la ligue",
            )
    except IntegrityError as exc:
        raise FantasyServiceError("Une Fantasy portant ce nom existe déjà sur ce serveur.") from exc

    return get_league(league_id=league_id, guild_id=guild_id)


def join_league(*, league_id: int, guild_id: int, discord_user_id: int, code=None) -> LeagueView:
    try:
        with transaction() as connection:
            league = _league_row(connection, league_id, guild_id, for_update=True)
            if league.status != "registration":
                raise FantasyServiceError("Les inscriptions de cette Fantasy sont fermées.")

            if league.invite_digest and not compare_digest(league.invite_digest, invite_hash(code) or ""):
                raise FantasyServiceError("Cette ligue est privée. Demande son code au propriétaire.")
            if connection.execute(
                text("""SELECT excluded FROM fantasy.manager WHERE league_id=:id
                AND discord_user_id=:user"""),
                dict(id=league_id, user=discord_user_id),
            ).scalar():
                raise FantasyServiceError("Exclusion active. Le propriétaire doit te réautoriser.")
            existing = connection.execute(
                text(
                    """
                    SELECT id
                    FROM fantasy.manager
                    WHERE league_id = :league_id AND discord_user_id = :discord_user_id AND enrolled
                    """
                ),
                {"league_id": league_id, "discord_user_id": discord_user_id},
            ).first()
            if existing is not None:
                raise FantasyServiceError("Tu es déjà inscrit dans cette Fantasy.")

            manager_count = int(
                connection.execute(
                    text("SELECT COUNT(*) FROM fantasy.manager WHERE league_id = :league_id AND enrolled"),
                    {"league_id": league_id},
                ).scalar_one()
            )
            if manager_count >= int(league.max_managers):
                raise FantasyServiceError("Cette Fantasy a déjà atteint sa limite de managers.")

            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.manager (league_id, discord_user_id)
                    VALUES (:league_id, :discord_user_id)
                    ON CONFLICT (league_id,discord_user_id) DO UPDATE SET enrolled=true, joined_at=now()
                    """
                ),
                {"league_id": league_id, "discord_user_id": discord_user_id},
            )
            season = _current_season_row(connection, league_id)
            record(connection, season.id, discord_user_id, "managers", "Inscription")
            if league.draft_at:
                from .planning import invite

                invite(connection, league, season, discord_user_id)
    except IntegrityError as exc:
        raise FantasyServiceError("Impossible de rejoindre cette Fantasy.") from exc

    return get_league(league_id=league_id, guild_id=guild_id)


def _league_view(league, season, managers) -> LeagueView:
    return LeagueView(
        league_id=int(league.id),
        name=str(league.name),
        status=str(league.status),
        owner_discord_id=int(league.owner_discord_id),
        scoring_mode=str(league.scoring_mode),
        max_managers=int(league.max_managers),
        season_id=int(season.id),
        season_name=str(season.name),
        managers=managers,
        draft_platform=league.draft_platform,
        draft_at=league.draft_at,
        draft_seconds=league.draft_seconds,
    )


def get_league(*, league_id: int, guild_id: int, viewer=None) -> LeagueView:
    with get_engine().connect() as connection:
        league = _league_row(connection, league_id, guild_id)
        check_view(connection, league, viewer)
        season = _current_season_row(connection, league_id)
        managers = _manager_views(_manager_rows(connection, league_id))
        return _league_view(league, season, managers)


def check_draft_pool(connection: Connection, managers: int) -> None:
    # Un ancien vivier peut encore être actif à la première synchronisation.
    # Une panne ultérieure conserve la dernière synchronisation 2027 réussie.
    connection.execute(text("SELECT pg_advisory_xact_lock_shared(20270116)"))
    if not connection.execute(
        text("""SELECT 1 FROM fantasy.sync_job
                WHERE kind='pool' AND source='leaguepedia-2027' AND last_success_at IS NOT NULL""")
    ).scalar():
        raise FantasyServiceError(
            "Effectifs 2027 incomplets. Attends la première synchronisation réussie dans `/fantasy status`."
        )
    counts = connection.execute(
        text("""
        WITH pool AS (
            SELECT t.id, t.competition_code, p.role,
                   count(*) OVER (PARTITION BY p.role) AS role_count
            FROM fantasy.pro_team t
            JOIN fantasy.pro_player_team_history h ON h.team_id=t.id AND h.valid_until IS NULL
            JOIN fantasy.pro_player p ON p.id=h.player_id AND p.active
            WHERE t.active
        )
        SELECT count(DISTINCT id) AS teams, count(*) AS players,
               count(DISTINCT competition_code) AS leagues,
               min(role_count) AS smallest_role, count(DISTINCT role) AS roles
        FROM pool
    """)
    ).one()
    if (
        counts.teams < managers
        or counts.players < 8 * managers
        or counts.leagues < 3
        or counts.roles < 5
        or counts.smallest_role < managers
    ):
        raise FantasyServiceError(
            "Effectifs LFL, LEC et LCS incomplets. Les inscriptions restent ouvertes. "
            "Consulte `/fantasy status` pour suivre la synchronisation."
        )


def draft_destination(platform: str, league_id: int) -> str:
    if platform == "discord":
        return "sur Discord avec `/fantasy draft_pick`"
    if platform == "web":
        origin = os.getenv("FANTASY_WEB_URL", "").strip().rstrip("/")
        link = f" <{origin}/ligues/{league_id}/draft>" if origin else ""
        return "sur le site Fantasy" + link
    raise FantasyServiceError("Choisis Discord ou le site Fantasy pour la draft.")


def start_draft(
    *,
    league_id: int,
    guild_id: int,
    requester_discord_id: int,
    seconds: int = 120,
    channel_id=None,
    scheduled=None,
    platform: str = "discord",
) -> DraftBoardView:
    with transaction() as connection:
        league = _league_row(connection, league_id, guild_id, for_update=True)
        if int(league.owner_discord_id) != int(requester_discord_id):
            raise FantasyServiceError("Seul le créateur de la Fantasy peut lancer le draft.")
        if league.status != "registration":
            raise FantasyServiceError("Cette Fantasy n'est plus en phase d'inscription.")
        if scheduled is not None:
            if league.draft_at != scheduled or scheduled > connection.execute(
                text("SELECT clock_timestamp()")
            ).scalar_one():
                raise FantasyServiceError("Programmation modifiée.")
            # Relire les réglages sous le verrou, même en cas de reprogrammation à heure identique.
            platform, seconds = league.draft_platform, league.draft_seconds
        elif league.draft_at and platform != league.draft_platform:
            raise FantasyServiceError(
                f"Draft prévue {draft_destination(league.draft_platform, league_id)}. "
                "Modifie ou retire la programmation avant de changer d’interface."
            )
        if not 30 <= seconds <= 1800:
            raise FantasyServiceError("Durée attendue entre 30 et 1 800 secondes.")
        destination = draft_destination(platform, league_id)

        season = _current_season_row(connection, league_id)
        managers = list(_manager_rows(connection, league_id, for_update=True))
        if len(managers) < 2:
            raise FantasyServiceError("Il faut au moins 2 managers pour lancer le draft.")
        if len(managers) > int(league.max_managers):
            raise FantasyServiceError("La Fantasy contient trop de managers.")

        check_draft_pool(connection, len(managers))
        shuffled = list(managers)
        SystemRandom().shuffle(shuffled)
        for draft_position, manager in enumerate(shuffled, start=1):
            connection.execute(
                text(
                    """
                    UPDATE fantasy.manager
                    SET draft_position = :draft_position
                    WHERE id = :manager_id
                    """
                ),
                {"draft_position": draft_position, "manager_id": int(manager.id)},
            )

        existing_draft = connection.execute(
            text("SELECT id, status FROM fantasy.draft WHERE season_id = :season_id FOR UPDATE"),
            {"season_id": int(season.id)},
        ).first()
        if existing_draft is None:
            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.draft (season_id, status, rounds, started_at)
                    VALUES (:season_id, 'active', :rounds, NOW())
                    """
                ),
                {"season_id": int(season.id), "rounds": ROUNDS},
            )
        elif existing_draft.status == "pending":
            connection.execute(
                text(
                    """
                    UPDATE fantasy.draft
                    SET status = 'active', started_at = NOW(), completed_at = NULL
                    WHERE id = :draft_id
                    """
                ),
                {"draft_id": int(existing_draft.id)},
            )
        else:
            raise FantasyServiceError("Un draft a déjà été lancé pour cette saison.")

        connection.execute(
            text("""UPDATE fantasy.league SET status='draft',draft_at=NULL,draft_platform=:platform,
                     draft_seconds=:seconds,channel_id=CASE WHEN announcements_enabled
                     THEN coalesce(channel_id,CASE WHEN invite_digest IS NULL THEN CAST(:channel AS bigint) END) END WHERE id=:id"""),
            dict(id=league_id, channel=channel_id, platform=platform, seconds=seconds),
        )
        connection.execute(
            text("""
            UPDATE fantasy.draft SET pick_seconds=:seconds,paused=false,
                pick_deadline=clock_timestamp()+make_interval(secs=>:seconds)
            WHERE season_id=:season
        """),
            dict(seconds=seconds, season=season.id),
        )
        connection.execute(
            text(
                "DELETE FROM fantasy.notice WHERE season_id=:s AND event_key LIKE 'invite:%' AND delivered_at IS NULL"
            ),
            dict(s=season.id),
        )
        _announce_turn(
            connection,
            season.id,
            shuffled[0].discord_user_id,
            1,
            "🐍 Draft lancé · " + " → ".join(f"<@{m.discord_user_id}>" for m in shuffled),
            destination=destination,
        )

    return get_draft_board(league_id=league_id, guild_id=guild_id)


def _resolve_player(connection: Connection, asset_name: str):
    rows = connection.execute(
        text(
            """
            SELECT
                p.id,
                p.handle,
                p.role,
                team.competition_code
            FROM fantasy.pro_player p
            JOIN LATERAL (
                SELECT history.team_id
                FROM fantasy.pro_player_team_history history
                WHERE history.player_id = p.id
                  AND history.valid_from <= NOW()
                  AND (history.valid_until IS NULL OR history.valid_until > NOW())
                ORDER BY history.valid_from DESC
                LIMIT 1
            ) current_team ON TRUE
            JOIN fantasy.pro_team team ON team.id = current_team.team_id
            WHERE p.active = TRUE AND team.active = TRUE
              AND LOWER(p.handle) = LOWER(:asset_name)
            """
        ),
        {"asset_name": asset_name},
    ).all()
    if not rows:
        raise FantasyServiceError("Joueur introuvable ou sans équipe active dans le pool Fantasy.")
    if len(rows) > 1:
        raise FantasyServiceError("Plusieurs joueurs portent ce nom dans le pool Fantasy.")
    return rows[0]


def _resolve_team(connection: Connection, asset_name: str):
    rows = connection.execute(
        text(
            """
            SELECT id, name, short_name, competition_code
            FROM fantasy.pro_team
            WHERE active = TRUE
              AND (
                    LOWER(name) = LOWER(:asset_name)
                 OR LOWER(COALESCE(short_name, '')) = LOWER(:asset_name)
                 OR LOWER(external_id) = LOWER(:asset_name)
              )
            """
        ),
        {"asset_name": asset_name},
    ).all()
    if not rows:
        raise FantasyServiceError("Équipe introuvable dans le pool Fantasy.")
    if len(rows) > 1:
        raise FantasyServiceError("Plusieurs équipes correspondent à ce nom.")
    return rows[0]


def _manager_pick_assets(connection: Connection, draft_id: int, manager_id: int):
    return connection.execute(
        text(
            """
            SELECT
                dp.overall_pick,
                dp.player_id,
                dp.team_id,
                coalesce(dp.draft_role, p.role) AS role,
                coalesce(dp.draft_competition, player_team.competition_code) AS player_competition,
                drafted_team.competition_code AS team_competition
            FROM fantasy.draft_pick dp
            LEFT JOIN fantasy.pro_player p ON p.id = dp.player_id
            LEFT JOIN LATERAL (
                SELECT team.competition_code
                FROM fantasy.pro_player_team_history history
                JOIN fantasy.pro_team team ON team.id = history.team_id
                WHERE history.player_id = dp.player_id
                  AND history.valid_from <= NOW()
                  AND (history.valid_until IS NULL OR history.valid_until > NOW())
                ORDER BY history.valid_from DESC
                LIMIT 1
            ) player_team ON TRUE
            LEFT JOIN fantasy.pro_team drafted_team ON drafted_team.id = dp.team_id
            WHERE dp.draft_id = :draft_id AND dp.manager_id = :manager_id
            ORDER BY dp.overall_pick
            """
        ),
        {"draft_id": draft_id, "manager_id": manager_id},
    ).all()


def _validate_candidate(
    *,
    manager_ids: list[int],
    manager_id: int,
    overall_pick: int,
    current_assets,
    candidate_type: str,
    candidate_role: Optional[str],
    candidate_competition: str,
) -> None:
    player_rows = [row for row in current_assets if row.player_id is not None]
    team_rows = [row for row in current_assets if row.team_id is not None]

    if candidate_type == "player" and len(player_rows) >= 8:
        raise FantasyServiceError("Tu possèdes déjà les 8 joueurs autorisés.")
    if candidate_type == "team" and team_rows:
        raise FantasyServiceError("Tu as déjà drafté une équipe professionnelle.")

    player_roles = {str(row.role) for row in player_rows}
    player_competitions = {
        str(row.player_competition) for row in player_rows if row.player_competition is not None
    }
    has_team = bool(team_rows)

    if candidate_type == "player":
        player_roles.add(str(candidate_role))
        player_competitions.add(str(candidate_competition))
    else:
        has_team = True

    missing = {role.value for role in PlayerRole if role.value not in player_roles}
    if not has_team:
        missing.add("TEAM")

    future_picks = remaining_picks_for_manager(
        manager_ids, manager_id, completed_picks=overall_pick, rounds=ROUNDS
    )
    if not can_still_complete_roster(missing, future_picks):
        raise FantasyServiceError("Ce pick rendrait impossible la constitution d'un roster complet.")

    future_player_picks = future_picks - (0 if has_team else 1)
    if len(player_competitions) < 2 and future_player_picks <= 0:
        raise FantasyServiceError("Tes 8 joueurs doivent représenter au moins deux championnats.")


def _materialize_rosters(connection: Connection, season_id: int, draft_id: int) -> None:
    managers = connection.execute(
        text(
            """
            SELECT m.id
            FROM fantasy.manager m
            JOIN fantasy.season s ON s.league_id = m.league_id
            WHERE s.id = :season_id AND m.enrolled
            ORDER BY m.draft_position
            """
        ),
        {"season_id": season_id},
    ).all()

    for manager in managers:
        rows = connection.execute(
            text(
                """
                SELECT
                    dp.overall_pick,
                    p.id AS player_id,
                    p.handle,
                    coalesce(dp.draft_role, p.role) AS role,
                    coalesce(dp.draft_competition, player_team.competition_code) AS player_competition,
                    team.id AS team_id,
                    team.name AS team_name,
                    team.competition_code AS team_competition
                FROM fantasy.draft_pick dp
                LEFT JOIN fantasy.pro_player p ON p.id = dp.player_id
                LEFT JOIN LATERAL (
                    SELECT current_team.competition_code
                    FROM fantasy.pro_player_team_history history
                    JOIN fantasy.pro_team current_team ON current_team.id = history.team_id
                    WHERE history.player_id = dp.player_id
                      AND history.valid_from <= NOW()
                      AND (history.valid_until IS NULL OR history.valid_until > NOW())
                    ORDER BY history.valid_from DESC
                    LIMIT 1
                ) player_team ON TRUE
                LEFT JOIN fantasy.pro_team team ON team.id = dp.team_id
                WHERE dp.draft_id = :draft_id AND dp.manager_id = :manager_id
                ORDER BY dp.overall_pick
                """
            ),
            {"draft_id": draft_id, "manager_id": int(manager.id)},
        ).all()

        players: list[PlayerAsset] = []
        team_asset: Optional[TeamAsset] = None
        for row in rows:
            if row.player_id is not None:
                if row.player_competition is None:
                    raise FantasyServiceError(
                        f"Le joueur {row.handle} n'a plus d'équipe active au moment de finaliser le draft."
                    )
                players.append(
                    PlayerAsset(
                        player_id=int(row.player_id),
                        handle=str(row.handle),
                        role=PlayerRole(str(row.role)),
                        competition=Competition(str(row.player_competition)),
                    )
                )
            elif row.team_id is not None:
                team_asset = TeamAsset(
                    team_id=int(row.team_id),
                    name=str(row.team_name),
                    competition=Competition(str(row.team_competition)),
                )

        if team_asset is None:
            raise FantasyServiceError("Un manager n'a pas drafté d'équipe professionnelle.")
        try:
            roster = choose_initial_roster(players, team_asset)
        except RosterValidationError as exc:
            raise FantasyServiceError(str(exc)) from exc

        for entry in roster:
            player_id = entry.player.player_id if entry.player is not None else None
            team_id = entry.team.team_id if entry.team is not None else None
            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.roster_asset
                        (season_id, manager_id, player_id, team_id, slot)
                    VALUES
                        (:season_id, :manager_id, :player_id, :team_id, :slot)
                    """
                ),
                {
                    "season_id": season_id,
                    "manager_id": int(manager.id),
                    "player_id": player_id,
                    "team_id": team_id,
                    "slot": entry.slot.value,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.roster_history
                        (season_id, manager_id, player_id, team_id, slot, valid_from, reason)
                    VALUES
                        (:season_id, :manager_id, :player_id, :team_id, :slot, NOW(), 'draft')
                    """
                ),
                {
                    "season_id": season_id,
                    "manager_id": int(manager.id),
                    "player_id": player_id,
                    "team_id": team_id,
                    "slot": entry.slot.value,
                },
            )


def _announce_turn(conn, season, user, number, message, *, destination):
    conn.execute(
        text("""
        INSERT INTO fantasy.notice (season_id,event_key,channel_id,body,expires_at)
        SELECT s.id, 'pick:' || d.id || ':' || CAST(:number AS text), coalesce(l.channel_id,0),
               '**Fantasy nº ' || l.id || '** · ' || :body || ' · <t:' ||
               floor(extract(epoch from d.pick_deadline)) || ':' || 'R>', d.pick_deadline
        FROM fantasy.season s JOIN fantasy.league l ON l.id=s.league_id
        JOIN fantasy.draft d ON d.season_id=s.id
        WHERE s.id=:season AND d.pick_deadline IS NOT NULL
        ON CONFLICT (season_id,event_key) DO UPDATE SET body=EXCLUDED.body,
            channel_id=EXCLUDED.channel_id, expires_at=EXCLUDED.expires_at, created_at=now(),
            next_attempt=now(), delivered_at=NULL, message_id=NULL,
            attempt_count=0, last_error=NULL, failed_at=NULL
    """),
        dict(season=season, number=number, body=f"{message} · choix nº {number} pour <@{user}> {destination}"),
    )


def _auto_choice(conn, draft_id, assets, **turn):
    roles = {a.role for a in assets if a.player_id}
    leagues = {a.player_competition for a in assets if a.player_id}
    pool = conn.execute(
        text("""
        SELECT p.handle AS name, p.role, t.competition_code AS code, p.substitute
        FROM fantasy.pro_player p JOIN fantasy.pro_player_team_history h
          ON h.player_id=p.id AND h.valid_until IS NULL
        JOIN fantasy.pro_team t ON h.team_id=t.id AND t.active
        WHERE p.active AND NOT EXISTS (
            SELECT FROM fantasy.draft_pick dp WHERE dp.draft_id=:draft AND dp.player_id=p.id)
        UNION ALL
        SELECT t.name, NULL, t.competition_code, false FROM fantasy.pro_team t
        WHERE t.active AND NOT EXISTS (
            SELECT FROM fantasy.draft_pick dp WHERE dp.draft_id=:draft AND dp.team_id=t.id)
        ORDER BY name
    """),
        dict(draft=draft_id),
    ).all()
    # Postes absents, diversité, équipe puis banc. Même validation que le choix manuel.
    preferences = conn.execute(
        text("""SELECT p.kind,p.name FROM fantasy.preference p
        JOIN fantasy.draft d ON p.season_id=d.season_id WHERE d.id=:d AND p.manager_id=:m
        ORDER BY p.id"""),
        dict(d=draft_id, m=turn["manager_id"]),
    ).all()
    order = {(p.kind, p.name): i for i, p in enumerate(preferences)}

    def priority(r):
        key = ("player" if r.role else "team", r.name)
        return (order.get(key, len(order)), r.role in roles, r.role is None, r.substitute, r.code in leagues)

    for row in sorted(pool, key=priority):
        kind = "player" if row.role else "team"
        try:
            _validate_candidate(
                **turn,
                current_assets=assets,
                candidate_type=kind,
                candidate_role=row.role,
                candidate_competition=row.code,
            )
            (_resolve_player if row.role else _resolve_team)(conn, row.name)
        except FantasyServiceError:
            continue
        return kind, row.name
    raise FantasyServiceError("Aucun choix automatique valide. Vérifie les effectifs.")


def pick_asset(
    *,
    league_id: int,
    guild_id: int,
    discord_user_id: int,
    asset_type: str,
    asset_name: str,
    platform: str = "discord",
    expected_draft_id: int | None = None,
    expected_pick: int | None = None,
    _due_draft: int | None = None,
) -> PickResult:
    asset_type = str(asset_type).lower().strip()
    if asset_type not in {"player", "team"}:
        raise FantasyServiceError("Le type d'asset doit être `player` ou `team`.")
    asset_name = _clean_name(asset_name, "Le nom de l'asset", max_length=100)

    try:
        with transaction() as connection:
            league = _league_row(connection, league_id, guild_id, for_update=True)
            if _due_draft is None:
                check_view(connection, league, discord_user_id)
            if league.status != "draft":
                raise FantasyServiceError("Aucun draft n'est actuellement actif pour cette Fantasy.")
            destination = draft_destination(league.draft_platform, league.id)
            if _due_draft is None and league.draft_platform != platform:
                raise FantasyServiceError(f"Pour cette draft, les choix se font uniquement {destination}.")

            season = _current_season_row(connection, league_id)
            draft = connection.execute(
                text(
                    """
                    SELECT id, status, rounds, paused, pick_deadline, clock_timestamp() AS db_now
                    FROM fantasy.draft
                    WHERE season_id = :season_id
                    FOR UPDATE
                    """
                ),
                {"season_id": int(season.id)},
            ).first()
            if draft is None or draft.status != "active":
                raise FantasyServiceError("Le draft n'est pas actif.")
            if expected_draft_id is not None and expected_draft_id != draft.id:
                raise FantasyServiceError("La draft a changé. Actualise le tableau.")

            if draft.paused:
                raise FantasyServiceError("Le draft est en pause.")
            due = bool(draft.pick_deadline and draft.db_now >= draft.pick_deadline)
            if _due_draft is not None and (draft.id != _due_draft or not due):
                raise FantasyServiceError("Ce tour n’est plus à traiter.")
            if _due_draft is None and due:
                raise FantasyServiceError("Temps écoulé. Choix automatique en cours.")
            managers = _manager_views(_manager_rows(connection, league_id))
            ordered_managers = [manager for manager in managers if manager.draft_position is not None]
            ordered_managers.sort(key=lambda manager: int(manager.draft_position))
            manager_ids = [manager.manager_id for manager in ordered_managers]
            if len(manager_ids) < 2:
                raise FantasyServiceError("Ordre de draft invalide.")

            completed_picks = int(
                connection.execute(
                    text("SELECT COUNT(*) FROM fantasy.draft_pick WHERE draft_id = :draft_id"),
                    {"draft_id": int(draft.id)},
                ).scalar_one()
            )
            total_picks = len(manager_ids) * ROUNDS
            if completed_picks >= total_picks:
                raise FantasyServiceError("Le draft est déjà terminé.")

            overall_pick = completed_picks + 1
            if expected_pick is not None and expected_pick != overall_pick:
                raise FantasyServiceError("Ce tour est terminé. Actualise le tableau.")
            expected_manager_id = manager_for_pick(manager_ids, overall_pick, rounds=ROUNDS)
            expected_manager = next(
                manager for manager in ordered_managers if manager.manager_id == expected_manager_id
            )
            current_assets = _manager_pick_assets(connection, draft.id, expected_manager_id)
            if _due_draft is not None:
                asset_type, asset_name = _auto_choice(
                    connection,
                    draft.id,
                    current_assets,
                    manager_ids=manager_ids,
                    manager_id=expected_manager_id,
                    overall_pick=overall_pick,
                )
            elif int(expected_manager.discord_user_id) != int(discord_user_id):
                raise FantasyServiceError(
                    f"Ce n'est pas ton tour. Le pick #{overall_pick} appartient à "
                    f"<@{expected_manager.discord_user_id}>."
                )

            player_id = None
            team_id = None
            candidate_role = None
            if asset_type == "player":
                asset = _resolve_player(connection, asset_name)
                player_id = int(asset.id)
                candidate_role = str(asset.role)
                competition = str(asset.competition_code)
                already_picked = connection.execute(
                    text(
                        """
                        SELECT 1 FROM fantasy.draft_pick
                        WHERE draft_id = :draft_id AND player_id = :player_id
                        """
                    ),
                    {"draft_id": int(draft.id), "player_id": player_id},
                ).first()
                asset_display_name = str(asset.handle)
            else:
                asset = _resolve_team(connection, asset_name)
                team_id = int(asset.id)
                competition = str(asset.competition_code)
                already_picked = connection.execute(
                    text(
                        """
                        SELECT 1 FROM fantasy.draft_pick
                        WHERE draft_id = :draft_id AND team_id = :team_id
                        """
                    ),
                    {"draft_id": int(draft.id), "team_id": team_id},
                ).first()
                asset_display_name = str(asset.short_name or asset.name)

            if already_picked is not None:
                raise FantasyServiceError("Cet asset a déjà été drafté.")

            _validate_candidate(
                manager_ids=manager_ids,
                manager_id=expected_manager_id,
                overall_pick=overall_pick,
                current_assets=current_assets,
                candidate_type=asset_type,
                candidate_role=candidate_role,
                candidate_competition=competition,
            )

            if _due_draft is None and draft.pick_deadline:
                if connection.execute(text("SELECT clock_timestamp()")).scalar_one() >= draft.pick_deadline:
                    raise FantasyServiceError("Temps écoulé. Choix automatique en cours.")
            round_number = ((overall_pick - 1) // len(manager_ids)) + 1
            connection.execute(
                text(
                    """
                    INSERT INTO fantasy.draft_pick
                        (draft_id, overall_pick, round_number, manager_id, player_id, team_id,
                         draft_role, draft_competition, picked_at)
                    VALUES
                        (:draft_id, :overall_pick, :round_number, :manager_id, :player_id, :team_id,
                         :role, :competition, clock_timestamp())
                    """
                ),
                {
                    "draft_id": int(draft.id),
                    "overall_pick": overall_pick,
                    "round_number": round_number,
                    "manager_id": expected_manager_id,
                    "role": candidate_role,
                    "competition": competition,
                    "player_id": player_id,
                    "team_id": team_id,
                },
            )

            connection.execute(
                text("""
                DELETE FROM fantasy.notice WHERE season_id=:season AND event_key LIKE 'pick:%'
                AND delivered_at IS NULL
            """),
                dict(season=season.id),
            )
            draft_completed = overall_pick == total_picks
            if draft_completed:
                _materialize_rosters(connection, int(season.id), int(draft.id))
                connection.execute(
                    text(
                        """
                        UPDATE fantasy.draft
                        SET status = 'completed', completed_at = clock_timestamp()
                        WHERE id = :draft_id
                        """
                    ),
                    {"draft_id": int(draft.id)},
                )
                connection.execute(
                    text("UPDATE fantasy.league SET status = 'active' WHERE id = :league_id"),
                    {"league_id": league_id},
                )
                connection.execute(
                    text(
                        """
                        UPDATE fantasy.season
                        SET starts_at = COALESCE(starts_at, clock_timestamp())
                        WHERE id = :season_id
                        """
                    ),
                    {"season_id": int(season.id)},
                )

                connection.execute(
                    text("""
                    INSERT INTO fantasy.notice (season_id,event_key,channel_id,body,expires_at)
                    SELECT :season,'draft-end',coalesce(channel_id,0),:body,now()+interval '1 day'
                    FROM fantasy.league WHERE id=:id
                    ON CONFLICT DO NOTHING
                """),
                    dict(
                        season=season.id,
                        id=league_id,
                        body=f"🏁 Dernier choix · {asset_display_name}. Retrouve ton équipe dans `/fantasy accueil`.",
                    ),
                )
            else:
                connection.execute(
                    text("""
                    UPDATE fantasy.draft SET pick_deadline=clock_timestamp()+make_interval(secs=>pick_seconds)
                    WHERE id=:draft
                """),
                    dict(draft=draft.id),
                )
                next_user = ordered_managers[
                    manager_ids.index(manager_for_pick(manager_ids, overall_pick + 1))
                ]
                label = "Choix automatique" if _due_draft else "Choix"
                _announce_turn(
                    connection,
                    season.id,
                    next_user.discord_user_id,
                    overall_pick + 1,
                    f"{label} de <@{expected_manager.discord_user_id}> · {asset_display_name}",
                    destination=destination,
                )
            pick_view = PickView(
                overall_pick=overall_pick,
                round_number=round_number,
                manager_id=expected_manager_id,
                discord_user_id=int(expected_manager.discord_user_id),
                asset_type=asset_type,
                asset_name=asset_display_name,
            )
    except IntegrityError as exc:
        raise FantasyServiceError(
            "Ce pick n'a pas pu être enregistré, probablement car l'asset vient d'être sélectionné."
        ) from exc

    return PickResult(pick=pick_view, draft_completed=draft_completed)


def list_leagues(guild_id, user):
    with get_engine().connect() as conn:
        return conn.execute(
            text("""
            SELECT l.id,l.name,l.status,l.max_managers,count(m.id) AS managers,
                   bool_or(m.discord_user_id=:user) AS mine
            FROM fantasy.league l JOIN fantasy.manager m ON m.league_id=l.id AND m.enrolled
            WHERE l.guild_id=:guild AND l.status IN ('registration','draft','active')
            GROUP BY l.id
            HAVING bool_or(m.discord_user_id=:user) OR (l.status='registration' AND l.invite_digest IS NULL)
            ORDER BY mine DESC,l.id DESC LIMIT 16
        """),
            dict(guild=guild_id, user=user),
        ).all()


def available_assets(league_id, guild_id, asset_type, search, viewer=None, *,
                     preparing=False, limit=25, offset=0):
    with get_engine().connect() as conn:
        league = _league_row(conn, league_id, guild_id)
        check_view(conn, league, viewer)
        if league.status != "draft" and not (preparing and league.status == "registration"):
            return []
        season = _current_season_row(conn, league_id)
        rows = conn.execute(
            text("""
            WITH picks AS (
                SELECT player_id, team_id FROM fantasy.draft_pick dp
                JOIN fantasy.draft d ON dp.draft_id=d.id WHERE d.season_id=:season
            ), pool AS (
                SELECT p.handle AS name, p.role || ' · ' || t.name AS detail, t.competition_code
                FROM fantasy.pro_player p
                JOIN fantasy.pro_player_team_history h ON h.player_id=p.id AND h.valid_until IS NULL
                JOIN fantasy.pro_team t ON h.team_id=t.id AND t.active
                WHERE :kind='player' AND p.active AND NOT EXISTS (SELECT 1 FROM picks WHERE player_id=p.id)
                UNION ALL
                SELECT t.name, coalesce(t.short_name,'Équipe'), t.competition_code
                FROM fantasy.pro_team t
                WHERE :kind='team' AND t.active AND NOT EXISTS (SELECT 1 FROM picks WHERE team_id=t.id)
            )
            SELECT * FROM pool WHERE position(lower(:search) in lower(name||' '||detail||' '||competition_code))>0
            ORDER BY position(lower(:search) in lower(name))=1 DESC, name, detail
            LIMIT :limit OFFSET :offset
        """),
            dict(kind=asset_type, season=season.id, search=search, limit=limit, offset=offset),
        )
        return [
            {"name": f"{r.name} · {r.detail} · {r.competition_code}"[:100], "value": r.name}
            for r in rows
            if len(r.name) <= 100
        ]


def get_draft_board(*, league_id: int, guild_id: int, viewer=None) -> DraftBoardView:
    with get_engine().connect() as connection:
        league_row = _league_row(connection, league_id, guild_id)
        check_view(connection, league_row, viewer)
        season = _current_season_row(connection, league_id)
        manager_rows = _manager_rows(connection, league_id)
        managers = _manager_views(manager_rows)
        league = _league_view(league_row, season, managers)

        draft = connection.execute(
            text(
                """
                SELECT id, status, pick_deadline, paused
                FROM fantasy.draft
                WHERE season_id = :season_id
                """
            ),
            {"season_id": int(season.id)},
        ).first()
        if draft is None:
            return DraftBoardView(
                league=league,
                draft_id=None,
                draft_status="pending",
                total_picks=len(managers) * ROUNDS,
                completed_picks=0,
                next_manager=None,
                picks=(),
            )

        rows = connection.execute(
            text(
                """
                SELECT
                    dp.overall_pick,
                    dp.round_number,
                    dp.manager_id,
                    m.discord_user_id,
                    CASE WHEN dp.player_id IS NOT NULL THEN 'player' ELSE 'team' END AS asset_type,
                    COALESCE(p.handle, team.short_name, team.name) AS asset_name
                FROM fantasy.draft_pick dp
                JOIN fantasy.manager m ON m.id = dp.manager_id
                LEFT JOIN fantasy.pro_player p ON p.id = dp.player_id
                LEFT JOIN fantasy.pro_team team ON team.id = dp.team_id
                WHERE dp.draft_id = :draft_id
                ORDER BY dp.overall_pick
                """
            ),
            {"draft_id": int(draft.id)},
        ).all()
        picks = tuple(
            PickView(
                overall_pick=int(row.overall_pick),
                round_number=int(row.round_number),
                manager_id=int(row.manager_id),
                discord_user_id=int(row.discord_user_id),
                asset_type=str(row.asset_type),
                asset_name=str(row.asset_name),
            )
            for row in rows
        )

        ordered_managers = [m for m in managers if m.draft_position is not None]
        ordered_managers.sort(key=lambda manager: int(manager.draft_position))
        total_picks = len(ordered_managers) * ROUNDS
        next_manager = None
        if draft.status == "active" and len(picks) < total_picks and ordered_managers:
            next_manager_id = manager_for_pick(
                [manager.manager_id for manager in ordered_managers],
                len(picks) + 1,
                rounds=ROUNDS,
            )
            next_manager = next(
                manager for manager in ordered_managers if manager.manager_id == next_manager_id
            )

        return DraftBoardView(
            league=league,
            draft_id=int(draft.id),
            draft_status=str(draft.status),
            total_picks=total_picks,
            completed_picks=len(picks),
            next_manager=next_manager,
            picks=picks,
            deadline=draft.pick_deadline if draft.status == "active" else None,
            paused=draft.paused,
        )
