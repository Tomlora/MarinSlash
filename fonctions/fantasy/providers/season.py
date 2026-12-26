"""Calendrier Cargo et statistiques complètes Riot V5 hébergées par Leaguepedia."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timezone

from ..locks import YEAR
from ..models import Competition
from .base import ProviderGame, ProviderMatch, ProviderPlayerGameStats, ProviderTeamGameStats, ScheduleProvider
from .leaguepedia import LEAGUE_NAMES, LeaguepediaProviderError, cargo, request_json


def parse_schedule(rows: list[dict]) -> list[ProviderMatch]:
    competitions = {name: code for code, name in LEAGUE_NAMES.items()}
    matches = {}
    for item in rows:
        row = item["title"]
        name = row["Name"]
        if (row["League"] not in competitions or row["IsQualifier"] == "1"
                or re.search("promotion|qualifier|relegation|nexus tour", name, re.I)):
            continue
        if not row.get("StartUTC") or row.get("HasTime") != "1":
            continue  # Ni jour fictif ni minuit par défaut.
        at = datetime.strptime(row["StartUTC"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        if at.year != YEAR:
            continue
        key = row["MatchId"]
        if not key or key in matches:
            raise LeaguepediaProviderError("Identifiant de série manquant ou en double.")
        status = "scheduled"
        games = 0
        if row.get("IsNullified") == "1" or row.get("FF") in {"1", "2"}:
            status = "cancelled"
        else:
            games = int(row.get("Team1Score") or 0) + int(row.get("Team2Score") or 0)
            if row.get("Winner") in {"1", "2"}:
                status = "completed"
            elif games:
                status = "live"
        matches[key] = ProviderMatch(
            key, competitions[row["League"]], name, at, row.get("Team1"), row.get("Team2"),
            status, int(row["BestOf"]) if row.get("BestOf") else None, games or None,
        )
    return list(matches.values())


class LeaguepediaSchedule(ScheduleProvider):
    async def fetch_schedule(self, competitions, start, end):
        names = ",".join(f"'{LEAGUE_NAMES[c]}'" for c in competitions)
        rows = await cargo({
            "tables": "MatchSchedule=M,Tournaments=T",
            "fields": ("M.MatchId,M.DateTime_UTC=StartUTC,M.Team1,M.Team2,M.Winner,"
                       "M.Team1Score,M.Team2Score,M.FF,T.League,T.Name,M.BestOf,"
                       "M.IsNullified,M.HasTime,T.IsQualifier"),
            "where": (f"T.Year='{YEAR}' AND T.League IN ({names}) "
                      f"AND M.DateTime_UTC >= '{start:%Y-%m-%d %H:%M:%S}' "
                      f"AND M.DateTime_UTC < '{end:%Y-%m-%d %H:%M:%S}'"),
            "join_on": "M.OverviewPage=T.OverviewPage",
            "order_by": "M.DateTime_UTC,M.MatchId",
        })
        return parse_schedule(rows)


def _champion(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Champion manquant")
    key = re.sub("[^a-z0-9]", "", name.lower())
    return {"monkeyking": "wukong", "nunuwillump": "nunu", "renataglasc": "renata"}.get(key, key)


def parse_game(rows: list[dict], data: dict, competition: Competition) -> ProviderGame:
    """Rapprocher par camp et champion, indépendamment de l'ordre des participants."""
    first = rows[0]
    if (len(rows) != 10 or len(data["participants"]) != 10 or len(data["teams"]) != 2
            or data.get("endOfGameResult") != "GameComplete"
            or len({r["Player"] for r in rows}) != 10 or not all(r["Player"] for r in rows)
            or len({r["GameId"] for r in rows}) != 1
            or sum(p["teamId"] == 100 for p in data["participants"]) != 5):
        raise ValueError("Partie incomplète")
    lineup = {(int(r["Side"]) * 100, _champion(r["Champion"])): r for r in rows}
    sides = {100: first["Team1"], 200: first["Team2"]}
    players, teams = [], []
    for p in data["participants"]:
        row = lineup.pop((p["teamId"], _champion(p["championName"])))
        players.append(ProviderPlayerGameStats(
            row["Player"], sides[p["teamId"]], p["kills"], p["deaths"], p["assists"],
            p["totalMinionsKilled"] + p["neutralMinionsKilled"], p["tripleKills"],
            p["quadraKills"], p["pentaKills"], raw={"role": row["Role"]},
        ))
    for team in data["teams"]:
        obj = team["objectives"]
        teams.append(ProviderTeamGameStats(
            sides[team["teamId"]], team["win"], obj["baron"]["kills"], obj["dragon"]["kills"],
            obj["tower"]["kills"], obj["champion"]["first"],
        ))
    winners = [t.team_external_id for t in teams if t.won]
    if len(winners) != 1 or len({t.team_external_id for t in teams}) != 2:
        raise ValueError("Résultat ambigu")
    return ProviderGame(
        first["GameId"], competition, "leaguepedia-v5", first["MatchId"], int(first["Num"]),
        datetime.fromtimestamp(data["gameStartTimestamp"] / 1000, timezone.utc),
        datetime.fromtimestamp(data["gameEndTimestamp"] / 1000, timezone.utc),
        int(data["gameDuration"]), winners[0], players, teams,
    )


async def fetch_games(
    series: dict[str, Competition], *, rejected: list[dict[str, str]] | None = None
) -> list[ProviderGame]:
    """Petit lot de séries ayant des manches à rattraper, y compris après un arrêt."""
    if not series:
        return []
    ids = ",".join("'" + key.replace("'", "''") + "'" for key in series)
    rows = await cargo({
        "tables": "ScoreboardGames=G,ScoreboardPlayers=P,PlayerRedirects=R",
        "fields": ("G.GameId,G.MatchId,G.RiotPlatformGameId,G.N_GameInMatch=Num,"
                   "G.Team1,G.Team2,P.Side,P.Role,P.Champion,R.OverviewPage=Player"),
        "join_on": "G.GameId=P.GameId,P.Link=R.AllName",
        "where": f"G.MatchId IN ({ids})",
        "order_by": "G.GameId,P.Side,P.Role",
    })
    grouped = defaultdict(list)
    for item in rows:
        row = item["title"]
        if row.get("RiotPlatformGameId") and row.get("MatchId") in series:
            grouped[row["RiotPlatformGameId"]].append(row)
    if not grouped:
        return []
    payload = await request_json({
        "action": "query", "format": "json", "prop": "revisions", "rvprop": "content",
        "rvslots": "main", "titles": "|".join(f"V5 data:{key}" for key in grouped),
    })
    # Parcourir les manches demandées, afin d'identifier aussi une page manquante
    # ou sans titre sans interrompre le traitement des autres réponses.
    pages = {}
    for page in payload["query"]["pages"].values():
        if isinstance(page, dict) and isinstance(page.get("title"), str):
            key = page["title"].partition(":")[2].replace(" ", "_")
            pages[key] = page
    games = []
    for key, group in grouped.items():
        first = group[0]
        try:
            page = pages[key]
            data = json.loads(page["revisions"][0]["slots"]["main"]["*"])
            if str(data["gameId"]) != key.rsplit("_", 1)[-1]:
                raise ValueError("Identifiant Riot incohérent")
            games.append(parse_game(group, data, series[first["MatchId"]]))
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError, OSError) as exc:
            if rejected is not None:
                reason = "Page V5 absente" if key not in pages else f"Données V5 invalides ({type(exc).__name__})"
                if type(exc) is ValueError:
                    reason = str(exc)[:200]
                rejected.append(dict(key=first.get("GameId") or key, series=first["MatchId"], reason=reason))
    return games
