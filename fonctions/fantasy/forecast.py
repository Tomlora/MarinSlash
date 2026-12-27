"""Comparaison des performances sur les mêmes journées validées."""

from .matchups import round_robin


def predictions(board):
    cycle = round_robin(list(board.users))
    previous = [dict(item for pair in duels for item in pair) for week, duels in board.rounds if week.closed][
        -5:
    ]
    for pair in cycle[len(board.rounds) % len(cycle)]:
        if pair.is_bye:
            yield board.users[pair.bye_manager_id], None, None, len(previous)
            continue
        a, b = board.users[pair.manager1_id], board.users[pair.manager2_id]
        # Une victoire virtuelle par camp limite les extrêmes sur petits échantillons.
        wins = sum(1 if r[a] > r[b] else 0.5 if r[a] == r[b] else 0 for r in previous)
        yield a, b, round(100 * (wins + 1) / (len(previous) + 2)), len(previous)


def forecast_text(board):
    lines = [f"**Pronostics · J{len(board.rounds) + 1}**"]
    for a, b, percent, n in predictions(board):
        if b is None:
            lines.append(f"<@{a}> · exempt")
        elif not n:
            lines.append(f"<@{a}> vs <@{b}> · historique insuffisant")
        else:
            lines.append(f"<@{a}> **{percent} %** · **{100 - percent} %** <@{b}>")
    if n:
        lines.append(
            f"Estimation indicative sur {n} journée(s) validée(s) · résultats lissés, sans effet sur les points."
        )
    return "\n".join(lines)
