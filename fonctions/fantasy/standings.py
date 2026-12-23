"""Recalcul à partir des manches uniques et de la composition à chaque échéance."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import text

from .database import transaction
from .matchups import round_robin
from .scoring import PlayerGameStats, TeamGameStats, score_player, score_team
from .service import FantasyServiceError, _current_season_row, _league_row, _manager_rows


@dataclass(frozen=True)
class Standings:
    name: str
    scoring: str
    totals: list
    rounds: list
    breakdowns: list


def aggregate(slots, mode):
    # La normalisation donne le même poids à chaque poste malgré les BO1/BO3/BO5.
    return round(sum(sum(values) / (len(values) if mode == "normalized" else 1)
                     for values in slots.values() if values), 3)


def standings(*, league_id, guild_id, discord_user_id=None):
    with transaction() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        league = _league_row(conn, league_id, guild_id)
        season = _current_season_row(conn, league_id)
        if league.status not in {"active", "finished"} or not season.starts_at:
            raise FantasyServiceError("Le classement sera disponible après le draft.")
        if season.scoring_rule_version != "riot_classic_v1":
            raise FantasyServiceError("Barème de cette saison non pris en charge.")
        users = {r.id: r.discord_user_id for r in _manager_rows(conn, league_id)}
        cycle = round_robin(list(users))
        weeks = conn.execute(text("""
            SELECT w.starts_at, w.locks_at, w.ends_at,
                   count(DISTINCT m.id) AS series, count(g.id) AS games,
                   bool_and(m.status='completed' AND m.games_expected IS NOT NULL AND
                       m.games_expected=(SELECT count(*) FROM fantasy.game WHERE schedule_id=m.id)
                   ) AND w.ends_at <= now() AS complete
            FROM fantasy.play_week w JOIN fantasy.match_schedule m
              ON m.scheduled_at_utc>=w.starts_at AND m.scheduled_at_utc<w.ends_at
            LEFT JOIN fantasy.game g ON g.schedule_id=m.id
            WHERE w.locks_at > :start AND w.locks_at <= now()
              AND w.locks_at < coalesce(:end, 'infinity'::timestamptz)
              AND m.status IN ('live','scheduled','completed')
            GROUP BY w.starts_at ORDER BY w.starts_at
        """), dict(start=season.starts_at, end=season.ends_at)).all()
        scores = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        rows = conn.execute(text("""
            SELECT w.starts_at, h.manager_id, h.slot,
                   p.kills,p.deaths,p.assists,p.cs,p.triple_kills,p.quadra_kills,p.penta_kills,
                   t.won,t.barons,t.dragons,t.towers,t.first_blood,g.duration_seconds
            FROM fantasy.play_week w
            JOIN fantasy.match_schedule m
              ON m.scheduled_at_utc>=w.starts_at AND m.scheduled_at_utc<w.ends_at
            JOIN fantasy.game g ON g.schedule_id=m.id
            JOIN fantasy.roster_history h ON h.season_id=:season
              AND h.valid_from < w.locks_at AND (h.valid_until IS NULL OR h.valid_until>=w.locks_at)
            LEFT JOIN fantasy.player_game_stats p ON p.game_id=g.id AND p.player_id=h.player_id
            LEFT JOIN fantasy.team_game_stats t ON t.game_id=g.id AND t.team_id=h.team_id
            WHERE w.locks_at > :start AND w.locks_at <= now()
              AND m.status IN ('live','completed') AND h.slot <> 'BENCH'
              AND (p.player_id IS NOT NULL OR t.team_id IS NOT NULL)
        """), dict(season=season.id, start=season.starts_at))
        for r in rows:
            if r.slot == "TEAM":
                points = score_team(TeamGameStats(r.won, r.barons, r.dragons, r.towers,
                                                   r.first_blood, r.duration_seconds))
            else:
                points = score_player(PlayerGameStats(r.kills, r.deaths, r.assists, r.cs,
                                                      r.triple_kills, r.quadra_kills, r.penta_kills))
            scores[r.starts_at][r.manager_id][r.slot].append(points)

    totals = dict.fromkeys(users, 0.0)
    rounds, breakdowns = [], []
    mine = next((i for i, user in users.items() if user == discord_user_id), None)
    for index, week in enumerate(weeks):
        points = {i: aggregate(scores[week.starts_at][i], league.scoring_mode) for i in users}
        for i in users:
            totals[i] += points[i]
        duels = []
        for match in cycle[index % len(cycle)]:
            duels.append(tuple((users[i], points[i]) for i in (match.manager1_id, match.manager2_id)
                               if i is not None))
        rounds.append((week, duels))
        breakdowns.append({slot: (len(values), aggregate({slot: values}, league.scoring_mode))
                           for slot, values in scores[week.starts_at][mine].items()} if mine else {})
    ranking = sorted(((users[i], round(totals[i], 3)) for i in users), key=lambda x: -x[1])
    return Standings(league.name, league.scoring_mode, ranking, rounds, breakdowns)
