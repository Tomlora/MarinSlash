"""Vues Discord et analyses à partir des données de la ligue."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import text

from .database import transaction
from .display import lineup_text, stamp
from .lineups import get_lineup
from .matchups import round_robin

from .scoring import PlayerGameStats, score_player
from .service import FantasyServiceError, _league_row
from .standings import best_lineup, standings, tie_break, medals
from .service import check_view


def duel_text(board):
    lines = ["**Confrontations · journées validées**", "V / N / D · Écart · Marqués · Points · Moyenne"]
    previous = None
    for pos, (user, row) in enumerate(board.table, 1):
        key = tie_break(row)
        if key != previous:
            rank = pos
        previous = key
        lines.append(
            f"`{rank}.` <@{user}> · {row[1]} / {row[2]} / {row[3]} · {row[5]:+.2f} · {row[6]:.2f} · **{row[0]} pts** · {float(key[0]):.2f}"
            + (f" · {row[4]} exemption(s)" if row[4] else "")
        )
    lines.append("3/1/0 · Classement par duel joué, puis écart moyen et points moyens. Exemptions exclues.")
    return "\n".join(lines)


def _members(board, week):
    for mid, assets in week.data.items():
        yield board.users[int(mid)], assets


def _active(assets):
    return sum(a["score"] for a in assets if a["slot"] != "BENCH")


def _top(week):
    return max(
        (
            a
            for assets in week.data.values()
            for a in assets
            if a["slot"] not in {"TEAM", "BENCH"} and a["games"]
        ),
        key=lambda a: a["score"],
        default=None,
    )


def recap(board, index):
    week, duels = board.rounds[index]
    lines = [f"**{board.name} · Journée {index + 1}** · {week.games} manches"]
    for pair in duels:
        lines.append(
            "  vs  ".join(f"<@{u}> **{p:.2f}**" for u, p in pair) + (" · exempt" if len(pair) == 1 else "")
        )
    mvp = _top(week)
    if mvp:
        lines.append(f"⭐ MVP titulaire · **{mvp['name']}** ({mvp['score']:.2f} pts)")
    return "\n".join(lines) + "\n\n" + duel_text(board)


def archive(*, league_id, guild_id, page=1, viewer=None):
    with transaction() as conn:
        league = _league_row(conn, league_id, guild_id)
        check_view(conn, league, viewer)
        rows = conn.execute(
            text("""
            SELECT s.name,a.archived_at,a.summary FROM fantasy.season_archive a
            JOIN fantasy.season s ON s.id=a.season_id WHERE s.league_id=:league
            ORDER BY a.archived_at DESC LIMIT 1 OFFSET :offset
        """),
            dict(league=league_id, offset=page - 1),
        ).first()
    if not rows:
        raise FantasyServiceError("Aucune saison archivée à cette page.")
    lines = [
        f"🏆 **{league.name} · {rows.name}** · {stamp(rows.archived_at, 'd')}",
        "Champion(s) · " + " et ".join(f"<@{u}>" for u in rows.summary["champions"]),
    ]
    if rows.summary.get("awards"):
        lines.append(medals(rows.summary["awards"]))
    totals = dict(rows.summary["totals"])
    for u, row in rows.summary["table"]:
        lines.append(f"<@{u}> · **{row[0]}** pts de duel · {totals[u]:.2f} pts Fantasy")
    return "\n".join(lines)


def report(*, view, number=None, page=1, **keys):
    if view == "assistant":
        from .advisor import assistant

        return assistant(**keys)
    if view in {"direct", "forme", "draft", "rivalites", "palmares"}:
        from . import analysis

        return analysis.report(**keys, view=view, number=number, page=page)
    if view == "archives":
        return archive(
            league_id=keys["league_id"], guild_id=keys["guild_id"], viewer=keys["discord_user_id"], page=page
        )
    if view in {"mercato", "managers", "notifications", "corrections"}:
        from .journal import history

        return history(**keys, kind=view, page=page)
    board = standings(**keys)
    if view == "pronostics":
        from .forecast import forecast_text

        return forecast_text(board)
    if view == "duels":
        return duel_text(board)
    if not board.rounds:
        raise FantasyServiceError("Aucune journée commencée depuis ce draft.")
    index = (number or len(board.rounds)) - 1
    if not 0 <= index < len(board.rounds):
        raise FantasyServiceError("Journée inconnue.")
    week = board.rounds[index][0]
    lines = [f"**{board.name} · J{index + 1}** · " + ("validée" if week.closed else "provisoire")]
    if view == "manches":
        rows = [
            f"#{g} · {a['name'][:32]} · {v:.2f} pts"
            for group in week.data.values()
            for a in group
            for g, v in a["games"]
        ]
        lines.append(f"Manches · page {page}/{max(1, (len(rows) + 19) // 20)}")
        lines.extend(rows[(page - 1) * 20 : page * 20] or ["Aucune manche sur cette page."])
    elif view == "simulation":
        mine = next((items for u, items in _members(board, week) if u == keys["discord_user_id"]), None)
        if not mine:
            raise FantasyServiceError("Simulation réservée aux managers de cette ligue.")
        best = best_lineup(mine)
        total = _active(mine)
        ideal = sum(a["score"] for a in best)
        lines += [
            f"Réalisé **{total:.2f}** · maximum légal **{ideal:.2f}** · gain possible **{ideal - total:.2f}**",
            "Banc · " + ", ".join(f"{a['name']} ({a['score']:.2f})" for a in mine if a["slot"] == "BENCH"),
            "**Composition optimale**",
        ]
        lines.extend(f"`{a['role']}` {a['name']} · {a['score']:.2f}" for a in best)
        hypothetical = []
        for u, score in board.totals:
            gain = 0
            for w, _ in board.rounds:
                items = next((group for user, group in _members(board, w) if u == user), [])
                gain += sum(a["score"] for a in best_lineup(items)) - _active(items)
            hypothetical.append((score + gain, u, gain))
        lines.append("**Général simulé · meilleures compositions chaque semaine**")
        lines.extend(
            f"<@{u}> · {score:.2f} ({gain:+.2f})" for score, u, gain in sorted(hypothetical, reverse=True)
        )
    elif view == "equipe":
        players = [a for group in week.data.values() for a in group if a["role"] != "TEAM"]
        # Pour chaque rôle, le meilleur de chaque championnat suffit à trouver la meilleure combinaison.
        candidates = {}
        for a in sorted(players, key=lambda a: a["score"]):
            candidates[a["role"], a["code"]] = a
        lines.append("**Équipe type des joueurs possédés · banc inclus**")
        lines.extend(
            f"`{a['role']}` **{a['name']}** · {a['code']} · {a['score']:.2f}"
            for a in best_lineup(list(candidates.values()))
        )
        teams = [a for group in week.data.values() for a in group if a["role"] == "TEAM"]
        if teams:
            top = max(teams, key=lambda a: a["score"])
            lines.append(f"`TEAM` {top['name']} · {top['score']:.2f}")
    elif view == "records":
        records, picks, bench = [], defaultdict(float), defaultdict(float)
        for n, (w, _) in enumerate(board.rounds, 1):
            for user, group in _members(board, w):
                records.append((_active(group), user, n))
                for a in group:
                    if a["pick"]:
                        picks[a["pick"], a["name"]] += a["score"]
                    if a["slot"] == "BENCH":
                        bench[user] += a["score"]
        lines = [f"**{board.name} · Records de saison**", "Meilleures journées"]
        lines.extend(f"J{n} · <@{u}> · **{p:.2f}**" for p, u, n in sorted(records, reverse=True)[:3])
        lines.append("**Meilleurs choix de draft · points produits, banc inclus**")
        lines.extend(
            f"#{pick} · {name} · {p:.2f}"
            for (pick, name), p in sorted(picks.items(), key=lambda pair: -pair[1])[:10]
        )
        lines.append("**Points sur le banc**")
        lines.extend(f"<@{u}> · {v:.2f}" for u, v in sorted(bench.items(), key=lambda pair: -pair[1]))
    else:
        raise FantasyServiceError("Vue inconnue.")
    return "\n".join(lines)


def warnings(conn, season, manager, cal):
    rows = conn.execute(
        text("""
        SELECT p.handle,p.active,p.substitute,t.name,t.competition_code,t.external_id,t.short_name
        FROM fantasy.roster_asset a JOIN fantasy.pro_player p ON p.id=a.player_id
        LEFT JOIN fantasy.pro_player_team_history h ON h.player_id=p.id AND h.valid_until IS NULL
        LEFT JOIN fantasy.pro_team t ON h.team_id=t.id
        WHERE a.season_id=:season AND a.manager_id=:manager AND a.slot<>'BENCH'
    """),
        dict(season=season, manager=manager),
    )
    alerts = []
    for r in rows:
        if not r.active or not r.name:
            alerts.append(f"{r.handle} hors effectif")
        elif r.substitute:
            alerts.append(f"{r.handle} annoncé remplaçant")
        elif r.competition_code not in cal.missing and not any(
            m.competition_code == r.competition_code
            and {m.team1_label, m.team2_label} & {r.name, r.external_id, r.short_name} - {None, ""}
            for m in cal.matches
        ):
            alerts.append(f"{r.handle} sans match identifié")
    return alerts


def dashboard(**keys):
    lineup = get_lineup(**keys)
    board = standings(**keys)
    user = keys["discord_user_id"]
    mid = next(m for m, u in board.users.items() if u == user)
    score = dict(board.totals)[user]
    rank = 1 + sum(s > score for _, s in board.totals)
    cal = lineup.calendar
    index = next((i for i, (w, _) in enumerate(board.rounds) if w.starts_at == cal.start), len(board.rounds))
    cycle = round_robin(list(board.users))
    pair = next(p for p in cycle[index % len(cycle)] if mid in (p.manager1_id, p.manager2_id))
    other = pair.manager1_id if mid == pair.manager2_id else pair.manager2_id
    rival = f"face à <@{board.users[other]}>" if other else "exempt"
    lines = [f"**{board.name}** · #{rank} · **{score:.2f} pts** · J{index + 1} {rival}", lineup_text(lineup)]
    if cal.matches:
        with transaction() as conn:
            season = conn.execute(
                text("SELECT max(id) FROM fantasy.season WHERE league_id=:id"), dict(id=keys["league_id"])
            ).scalar()
            alerts = warnings(conn, season, mid, cal)
        if alerts:
            lines.append("⚠️ " + " · ".join(alerts))
    if cal.next_lock:
        lines.append("Prochaine limite connue · " + stamp(cal.next_lock))
    return "\n".join(lines), board.users.get(other)


def player_search(query, team=False):
    with transaction() as conn:
        if team:
            return list(
                conn.execute(
                    text("""SELECT name FROM fantasy.pro_team WHERE active
                   AND position(lower(:q) in lower(name))>0 ORDER BY name LIMIT 25"""),
                    dict(q=query),
                ).scalars()
            )
        return [
            r.handle
            for r in conn.execute(
                text("""
            SELECT handle FROM fantasy.pro_player WHERE active
            AND position(lower(:q) in lower(handle))>0 ORDER BY handle LIMIT 25
        """),
                dict(q=query),
            )
        ]


def profiles(names):
    lines = []
    with transaction() as conn:
        for name in names:
            players = conn.execute(
                text("""
                SELECT p.id,p.handle,p.role,p.substitute,t.name,t.short_name,t.external_id,t.competition_code
                FROM fantasy.pro_player p JOIN fantasy.pro_player_team_history h
                  ON h.player_id=p.id AND h.valid_until IS NULL
                JOIN fantasy.pro_team t ON t.id=h.team_id
                WHERE lower(p.handle)=lower(:name) AND p.active
            """),
                dict(name=name.strip()),
            ).all()
            if len(players) != 1:
                raise FantasyServiceError(f"Joueur absent ou ambigu · {name[:60]}")
            p = players[0]
            rows = conn.execute(
                text("""
                SELECT s.* FROM fantasy.player_game_stats s JOIN fantasy.game g ON s.game_id=g.id
                JOIN fantasy.match_schedule m ON m.id=g.schedule_id
                WHERE s.player_id=:id AND m.status IN ('live','completed')
                AND extract(year FROM m.scheduled_at_utc AT TIME ZONE 'UTC')=2027
                ORDER BY g.started_at DESC,g.id DESC
            """),
                dict(id=p.id),
            )
            scores = [
                score_player(
                    PlayerGameStats(**{k: getattr(r, k) for k in PlayerGameStats.__dataclass_fields__})
                )
                for r in rows
            ]
            lines.append(
                f"**{p.handle}** · {p.role} · {p.name} · {p.competition_code}"
                + (" · remplaçant" if p.substitute else "")
            )
            if scores:
                lines += [
                    f"{len(scores)} manches · moyenne **{sum(scores) / len(scores):.2f}**",
                    "Récentes → anciennes · " + " / ".join(f"{s:.2f}" for s in scores[:5]),
                ]
            else:
                lines.append("Aucune manche 2027 enregistrée.")
            upcoming = conn.execute(
                text("""
                SELECT scheduled_at_utc,team1_label,team2_label FROM fantasy.match_schedule
                WHERE competition_code=:code AND status='scheduled' AND scheduled_at_utc>now()
                  AND (team1_label=ANY(:names) OR team2_label=ANY(:names))
                ORDER BY scheduled_at_utc LIMIT 3
            """),
                dict(code=p.competition_code, names=[p.name, p.short_name, p.external_id]),
            ).all()
            lines.extend(
                [f"{stamp(m.scheduled_at_utc)} · {m.team1_label} – {m.team2_label}" for m in upcoming]
                or ["Prochain adversaire à confirmer."]
            )
    return "\n".join(lines)
