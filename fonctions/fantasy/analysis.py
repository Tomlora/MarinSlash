"""Lectures de ligue. Les résultats provisoires restent hors des analyses historiques."""

from collections import defaultdict
from statistics import mean

from sqlalchemy import text

from .database import transaction
from .display import stamp
from .service import FantasyServiceError, _current_season_row, _league_row, check_view
from .standings import _build, closed_duels


def live(board, user, number):
    if not board.rounds:
        return "Aucune journée commencée depuis la draft. Consulte `/fantasy calendrier`."
    number = number or len(board.rounds)
    if not 1 <= number <= len(board.rounds):
        raise FantasyServiceError("Journée inconnue.")
    week, duels = board.rounds[number - 1]
    status = "validée" if week.closed else "provisoire · actualise après chaque import"
    lines = [
        f"**{board.name} · J{number} du {stamp(week.starts_at, 'd')}** · {status}",
        f"{week.games} manche(s) importée(s) · {week.series} série(s) au calendrier",
    ]
    for pair in duels:
        duel = "  vs  ".join(f"<@{u}> **{score:.2f}**" for u, score in pair)
        if len(pair) == 1:
            duel += " · exempt"
        else:
            duel += f" · écart {abs(pair[0][1] - pair[1][1]):.2f}"
        lines.append(duel)
    mine = next((str(mid) for mid, uid in board.users.items() if uid == user), None)
    if mine in week.data:
        lines.append("\n**Mes titulaires**")
        for a in week.data[mine]:
            if a["slot"] != "BENCH":
                detail = f"{a['score']:.2f} pts en {len(a['games'])} manche(s)" if a["games"] else "aucune manche"
                lines.append(f"`{a['slot']}` {a['name'][:32]} · {detail}")
    return "\n".join(lines)


def power_ranking(board):
    recent = [duels for week, duels in board.rounds if week.closed][-5:]
    if not recent:
        return "Le classement de forme sera disponible après la première journée validée."
    scores = defaultdict(list)
    for duels in recent:
        for pair in duels:
            for uid, value in pair:
                scores[uid].append(value)
    averages = {uid: round(mean(values), 3) for uid, values in scores.items()}
    lines = [
        f"**{board.name} · Forme des {len(recent)} dernières journées validées**",
        "Moyenne Fantasy, exemptions incluses · scores du plus récent au plus ancien",
    ]
    for uid in sorted(averages, key=averages.get, reverse=True):
        rank = 1 + sum(value > averages[uid] for value in averages.values())
        form = " / ".join(f"{n:.1f}" for n in reversed(scores[uid]))
        lines.append(f"`{rank}.` <@{uid}> · **{averages[uid]:.2f} pts** · {form}")
    return "\n".join(lines)


def draft_review(board, picks):
    """Note relative aux autres choix du poste. Un échange ne change pas l'auteur du choix."""
    totals = defaultdict(float)
    weeks = [week for week, _ in board.rounds if week.closed]
    if not weeks:
        return "La draft sera notée après la première journée validée."
    for week in weeks:
        for roster in week.data.values():
            for asset in roster:
                if asset["pick"]:
                    totals[asset["pick"]] += asset["score"]
    ratings = defaultdict(list)
    bargains = []
    for pick in picks:
        score = round(totals[pick.overall_pick], 3)
        others = [round(totals[p.overall_pick], 3) for p in picks
                  if p.role == pick.role and p.overall_pick != pick.overall_pick]
        if not others:
            continue
        grade = 10 * mean(1 if score > v else 0.5 if score == v else 0 for v in others)
        ratings[board.users[pick.manager_id]].append(grade)
        if pick.round_number >= 5 and score > mean(others):
            bargains.append((score - mean(others), pick))
    lines = [
        f"**{board.name} · Draft après {len(weeks)} journée(s) validée(s)**",
        "Chaque choix est comparé aux autres du même poste. Victoire 10, égalité 5, défaite 0.",
        "Points produits dans les effectifs de la ligue, banc compris, crédités au manager de la draft.",
    ]
    for uid in sorted(ratings, key=lambda u: mean(ratings[u]), reverse=True):
        lines.append(f"<@{uid}> · **{mean(ratings[uid]):.1f}/10**")
    lines.append("**Bons choix dès le 5e tour** · écart à la moyenne des autres choix du poste")
    for gain, pick in sorted(bargains, key=lambda item: -item[0])[:3]:
        lines.append(f"#{pick.overall_pick} · {pick.name[:32]} · <@{board.users[pick.manager_id]}> · +{gain:.2f}")
    if not bargains:
        lines.append("Aucun choix tardif au-dessus de la moyenne.")
    return "\n".join(lines)


def _paginate(title, rows, page):
    pages = max(1, (len(rows) + 9) // 10)
    if not 1 <= page <= pages:
        raise FantasyServiceError(f"Choisis une page de 1 à {pages}.")
    lines = rows[(page - 1) * 10 : page * 10]
    hint = [f"Suite avec `/fantasy bilan` et `page:{page + 1}`."] if page < pages else []
    return "\n".join([f"{title} · page {page}/{pages}", *lines, *hint])


def hall_of_fame(archives, page):
    if not archives:
        return "Aucun split archivé pour cette ligue."
    stats = defaultdict(lambda: [0, 0, 0, 0.0])
    for summary in archives:
        for uid, score in summary["totals"]:
            row = stats[uid]
            row[0] += uid in summary["champions"]
            row[1] += 1
            row[2] += sum(uid in winners for winners in summary.get("awards", {}).values())
            row[3] += score
    rows = [
        f"<@{uid}> · **{titles} titre(s)** en {count} split(s) · {awards} trophée(s) · {total:.2f} pts"
        for uid, (titles, count, awards, total) in sorted(
            stats.items(), key=lambda item: (item[1][0], item[1][2], item[1][3]), reverse=True
        )
    ]
    return _paginate("🏆 **Palmarès de la ligue** · trophées dont titres", rows, page)


def rivalries(archives, current, page):
    stats = defaultdict(lambda: [0, 0, 0, 0.0])
    for split in [*(a.get("duels", []) for a in archives), current]:
        for pair in split:
            (a, x), (b, y) = sorted(pair)
            row = stats[a, b]
            row[0 if x > y else 1 if x == y else 2] += 1
            row[3] += x - y
    title = "**Rivalités · duels validés**\nV / N / D et écart cumulé du premier manager"
    legacy = sum("duels" not in a for a in archives)
    if legacy:
        title += f"\n{legacy} ancienne(s) archive(s) sans détail des duels exclue(s)"
    rows = [
        f"<@{a}> vs <@{b}> · **{w} / {d} / {l}** · {diff:+.2f} pts"
        for (a, b), (w, d, l, diff) in sorted(
            stats.items(), key=lambda item: (-sum(item[1][:3]), item[0])
        )
    ]
    return _paginate(title, rows or ["Aucun duel validé disponible."], page)


def report(*, league_id, guild_id, discord_user_id, view, page=1, number=None):
    with transaction() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        league = _league_row(conn, league_id, guild_id)
        check_view(conn, league, discord_user_id)
        season = _current_season_row(conn, league_id)
        if view in {"rivalites", "palmares"}:
            archives = conn.scalars(text("""
                SELECT a.summary FROM fantasy.season_archive a
                JOIN fantasy.season s ON s.id=a.season_id
                WHERE s.league_id=:league ORDER BY s.id
            """), dict(league=league_id)).all()
            if view == "palmares":
                return hall_of_fame(archives, page)
            current = closed_duels(_build(conn, league, season)) if league.status == "active" else []
            return rivalries(archives, current, page)
        board = _build(conn, league, season, discord_user_id)
        if view == "direct":
            body = live(board, discord_user_id, number)
            if board.rounds and not board.rounds[(number or len(board.rounds)) - 1][0].closed:
                job = conn.execute(text("""
                    SELECT last_success_at, last_error FROM fantasy.sync_job WHERE kind='results'
                """)).first()
                if job and job.last_success_at:
                    body += f"\nDernière vérification des résultats réussie {stamp(job.last_success_at, 'R')}."
                if job and job.last_error:
                    body += "\n⚠️ Dernière tentative d’import en échec. Les scores peuvent être incomplets."
            return body
        if view == "forme":
            return power_ranking(board)
        if view == "draft":
            picks = conn.execute(text("""
                SELECT p.overall_pick, p.round_number, p.manager_id,
                       coalesce(p.draft_role, pro.role, 'TEAM') AS role,
                       coalesce(pro.handle,t.name) AS name
                FROM fantasy.draft_pick p JOIN fantasy.draft d ON p.draft_id=d.id
                LEFT JOIN fantasy.pro_player pro ON p.player_id=pro.id
                LEFT JOIN fantasy.pro_team t ON p.team_id=t.id
                WHERE d.season_id=:season ORDER BY p.overall_pick
            """), dict(season=season.id)).all()
            return draft_review(board, picks)
        raise FantasyServiceError("Vue inconnue.")
