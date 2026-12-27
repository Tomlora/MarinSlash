"""Saison de démonstration reproductible en mémoire. Aucun accès à la base."""

from random import Random
from datetime import datetime, timedelta, timezone
from .draft import snake_order
from .matchups import round_robin
from .models import Competition, PlayerRole, PlayerAsset, TeamAsset
from .roster import choose_initial_roster, validate_final_roster
from .scoring import PlayerGameStats, TeamGameStats, score_player, score_team
from .standings import Standings, Week, duel_table, awards, medals

NAMES = ["Atlas", "Orion", "Vega", "Nova", "Sirius", "Nox", "Lyra", "Aster"]
HANDLES = ["Kauri", "Vesper", "Kyro", "Sora", "Yuna", "Alto", "Zephyr", "Mistral"]


def simulate(count=4, weeks=6, seed=2027):
    if not (2 <= count <= 8 and 1 <= weeks <= 52):
        raise ValueError("2 à 8 managers et 1 à 52 journées.")
    rng = Random(seed)
    users = {i: i for i in range(1, count + 1)}
    picks = {i: [] for i in users}
    teams = {}
    for pick, user in enumerate(snake_order(list(users)), 1):
        index = len(picks[user])
        league = list(Competition)[(index + user) % 3]
        if index == 8:
            teams[user] = TeamAsset(pick, "Team " + NAMES[user - 1], league)
        else:
            role = list(PlayerRole)[index % 5]
            picks[user].append(PlayerAsset(pick, HANDLES[index] + str(user), role, league))
    lineups = {u: choose_initial_roster(picks[u], teams[u]) for u in users}
    rounds = []
    totals = dict.fromkeys(users, 0)
    cycle = round_robin(list(users))
    for j in range(weeks):
        data, points = {}, {}
        for u, entries in lineups.items():
            validate_final_roster(entries)
            group = data[str(u)] = []
            for e in entries:
                if e.player:
                    score = score_player(
                        PlayerGameStats(
                            rng.randrange(10), rng.randrange(8), rng.randrange(17), rng.randrange(60, 351)
                        )
                    )
                    name, role, code = e.player.handle, e.player.role.value, e.player.competition.value
                else:
                    score = score_team(
                        TeamGameStats(
                            bool(rng.randrange(2)), rng.randrange(3), rng.randrange(5), rng.randrange(12)
                        )
                    )
                    name, role, code = e.team.name, "TEAM", e.team.competition.value
                group.append(
                    dict(
                        slot=e.slot.value,
                        name=name,
                        role=role,
                        code=code,
                        score=score,
                        games=[[j + 1, score]],
                    )
                )
            points[u] = round(sum(a["score"] for a in group if a["slot"] != "BENCH"), 3)
            totals[u] = round(totals[u] + points[u], 3)
        at = datetime(2027, 1, 4, 8, tzinfo=timezone.utc) + timedelta(weeks=j)
        week = Week(at, at, at + timedelta(weeks=1), 0, 0, True, True, data)
        duels = [
            tuple((u, points[u]) for u in (pair.manager1_id, pair.manager2_id) if u is not None)
            for pair in cycle[j % len(cycle)]
        ]
        rounds.append((week, duels))
    board = Standings(
        "Ligue Horizon",
        "classic_sum",
        sorted(totals.items(), key=lambda x: -x[1]),
        rounds,
        [],
        duel_table(users, rounds),
        users,
    )
    names = dict(zip(users, NAMES))
    body = [
        f"**Démonstration fictive · {count} managers · {weeks} journées**",
        f"{count * 9} choix en serpent · aucune donnée enregistrée",
        medals(awards(board), names.get),
        "",
        "**Classement · points par duel et total Fantasy**",
    ]
    for u, r in board.table:
        body.append(f"{names[u]} · {r[0] / max(1, sum(r[1:4])):.2f} · {totals[u]:.2f} pts")
    return board, names, "\n".join(body)
