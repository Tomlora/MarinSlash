from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Sequence

import aiohttp

from ..locks import YEAR
from ..models import Competition, PlayerRole
from .base import PlayerProvider, ProviderPlayer, ProviderTeam


LEAGUEPEDIA_API = "https://lol.fandom.com/api.php"

LEAGUE_NAMES = {
    Competition.LEC: "LoL EMEA Championship",
    Competition.LCS: "League of Legends Championship Series",
    Competition.LFL: "La Ligue Française",
}

ROLE_MAP = {
    "top": PlayerRole.TOP,
    "jungle": PlayerRole.JUNGLE,
    "jungler": PlayerRole.JUNGLE,
    "mid": PlayerRole.MID,
    "middle": PlayerRole.MID,
    "bot": PlayerRole.ADC,
    "adc": PlayerRole.ADC,
    "ad carry": PlayerRole.ADC,
    "support": PlayerRole.SUPPORT,
}

# Les places LFL issues des qualifications peuvent être renseignées tardivement.
TEAM_COUNTS = {Competition.LEC: 10, Competition.LCS: 8, Competition.LFL: 16}


class LeaguepediaProviderError(RuntimeError):
    pass


async def request_json(params: dict, timeout_seconds: int = 30) -> dict:
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    headers = {"User-Agent": "MarinSlash-Fantasy/2027 (https://github.com/Tomlora/MarinSlash)"}
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(LEAGUEPEDIA_API, params=params, raise_for_status=True) as response:
                payload = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        raise LeaguepediaProviderError(f"Leaguepedia indisponible ({type(exc).__name__}).") from exc
    if not isinstance(payload, dict) or "error" in payload:
        raise LeaguepediaProviderError("Requête Leaguepedia refusée. Nouvel essai automatique.")
    return payload


async def cargo(params: dict, timeout_seconds: int = 30) -> list[dict]:
    rows = []
    for offset in range(0, 5000, 500):
        payload = await request_json({
            "action": "cargoquery", "format": "json", **params, "limit": 500, "offset": offset,
        }, timeout_seconds)
        page = payload.get("cargoquery")
        if not isinstance(page, list) or any(not isinstance(i.get("title"), dict) for i in page):
            raise LeaguepediaProviderError("Réponse Cargo incomplète.")
        rows.extend(page)
        if len(page) < 500:
            return rows
    raise LeaguepediaProviderError("Réponse Cargo tronquée.")


class LeaguepediaPlayerProvider(PlayerProvider):
    """Fetch the current LEC/LCS/LFL player pool from Leaguepedia Cargo.

    The latest sufficiently populated non-playoff tournament is selected for
    each competition. TournamentRosters determines which teams belong to that
    split, while Players.Team and Players.Role provide the player's current
    team and current primary role.

    ``fetch_teams`` and ``fetch_players`` share the same parsed snapshot.
    """

    def __init__(self, *, timeout_seconds: int = 30):
        self.timeout_seconds = timeout_seconds
        self._cached_competitions: tuple[Competition, ...] | None = None
        self._cached_teams: tuple[ProviderTeam, ...] | None = None
        self._cached_players: tuple[ProviderPlayer, ...] | None = None

    @staticmethod
    def _normalise_competitions(
        competitions: Iterable[Competition],
    ) -> tuple[Competition, ...]:
        values = tuple(dict.fromkeys(Competition(value) for value in competitions))
        if not values:
            raise LeaguepediaProviderError("Aucun championnat demandé.")
        unsupported = [value for value in values if value not in LEAGUE_NAMES]
        if unsupported:
            raise LeaguepediaProviderError(
                "Championnat Leaguepedia non supporté : "
                + ", ".join(value.value for value in unsupported)
            )
        return values

    async def _load(
        self, competitions: Iterable[Competition]
    ) -> tuple[tuple[ProviderTeam, ...], tuple[ProviderPlayer, ...]]:
        requested = self._normalise_competitions(competitions)
        if (
            self._cached_competitions == requested
            and self._cached_teams is not None
            and self._cached_players is not None
        ):
            return self._cached_teams, self._cached_players

        league_values = ",".join(
            "'" + LEAGUE_NAMES[competition].replace("'", "''") + "'"
            for competition in requested
        )
        year = YEAR

        params = {
            "action": "cargoquery",
            "format": "json",
            "tables": "Tournaments=Tor,TournamentRosters=TR,Players=P,Teams=Tm",
            "fields": (
                "Tor.League=League,Tor.Name=Tournament,Tor.DateStart=DateStart,"
                "TR.Team=TournamentTeam,"
                "P.ID=PlayerId,P.Player=Player,P.OverviewPage=PlayerPage,"
                "P.Team=CurrentTeam,P.Role=CurrentRole,P.IsSubstitute=Substitute,"
                "Tm.Short=TeamShort"
            ),
            "where": (
                f"Tor.League IN ({league_values}) "
                f"AND Tor.Year = '{year}' AND Tor.DateStart >= '{year}-01-01' "
                "AND Tor.IsQualifier = 0 "
                "AND Tor.Name NOT LIKE '%Playoff%' "
                "AND Tor.Name NOT LIKE '%Promotion%' "
                "AND P.Role IN ('Top','Jungle','Mid','Bot','Support')"
            ),
            "join_on": (
                "Tor.OverviewPage=TR.OverviewPage,"
                "TR.Team=P.Team,"
                "P.Team=Tm.OverviewPage"
            ),
            "order_by": "Tor.DateStart DESC,Tor.Name,P.OverviewPage",
        }
        raw_rows = await cargo(params, self.timeout_seconds)

        teams, players = self._parse_rows(raw_rows, requested)
        self._cached_competitions = requested
        self._cached_teams = teams
        self._cached_players = players
        return teams, players

    @staticmethod
    def _parse_rows(
        raw_rows: list[dict], requested: Sequence[Competition]
    ) -> tuple[tuple[ProviderTeam, ...], tuple[ProviderPlayer, ...]]:
        reverse_leagues = {name: competition for competition, name in LEAGUE_NAMES.items()}
        requested_set = set(requested)

        grouped: dict[tuple[Competition, str, str], list[dict]] = defaultdict(list)
        tournament_teams: dict[tuple[Competition, str, str], set[str]] = defaultdict(set)

        for item in raw_rows:
            title = item.get("title", {}) if isinstance(item, dict) else {}
            if not isinstance(title, dict):
                continue

            competition = reverse_leagues.get(str(title.get("League") or ""))
            if competition not in requested_set:
                continue

            tournament = str(title.get("Tournament") or "").strip()
            date_start = str(title.get("DateStart") or "").strip()
            tournament_team = str(title.get("TournamentTeam") or "").strip()
            if not tournament or not date_start or not tournament_team:
                continue

            key = (competition, date_start, tournament)
            grouped[key].append(title)
            tournament_teams[key].add(tournament_team)

        selected_keys: dict[Competition, tuple[Competition, str, str]] = {}
        for competition in requested:
            candidates = [
                key
                for key in grouped
                if key[0] == competition
                and len(tournament_teams[key]) >= TEAM_COUNTS[competition]
            ]
            if not candidates:
                continue
            today = datetime.now(timezone.utc).date().isoformat()
            started = [key for key in candidates if key[1] <= today]
            selected_keys[competition] = max(started) if started else min(candidates)

        teams: dict[tuple[Competition, str], ProviderTeam] = {}
        players: dict[str, ProviderPlayer] = {}

        for competition, selected_key in selected_keys.items():
            for title in grouped[selected_key]:
                current_team = str(title.get("CurrentTeam") or "").strip()
                tournament_team = str(title.get("TournamentTeam") or "").strip()
                player_page = str(title.get("PlayerPage") or "").strip()
                handle = str(title.get("Player") or title.get("PlayerId") or "").strip()
                role_text = str(title.get("CurrentRole") or "").strip().lower()
                role = ROLE_MAP.get(role_text)

                # Because TR.Team is joined to Players.Team, these should agree.
                # Keep the explicit guard so a malformed Cargo row is ignored.
                if current_team != tournament_team:
                    continue
                if not current_team or not player_page or not handle or role is None:
                    continue

                team_key = (competition, current_team)
                if team_key not in teams:
                    short_name = str(title.get("TeamShort") or "").strip() or None
                    teams[team_key] = ProviderTeam(
                        external_id=current_team,
                        name=current_team,
                        short_name=short_name,
                        competition=competition,
                    )

                players[player_page] = ProviderPlayer(
                    external_id=player_page,
                    handle=handle,
                    role=role,
                    substitute=str(title.get("Substitute")) == "1",
                    team_external_id=current_team,
                    competition=competition,
                )

        return tuple(teams.values()), tuple(players.values())

    async def fetch_teams(
        self, competitions: Iterable[Competition]
    ) -> Sequence[ProviderTeam]:
        teams, _ = await self._load(competitions)
        return teams

    async def fetch_players(
        self, competitions: Iterable[Competition]
    ) -> Sequence[ProviderPlayer]:
        _, players = await self._load(competitions)
        return players
