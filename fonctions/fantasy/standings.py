"""Les journées ouvertes se recalculent. Les journées validées relisent leur résultat figé."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import product
from fractions import Fraction
from datetime import timedelta
from .journal import record, announce
from .service import check_view

from sqlalchemy import text

from .calendar import read_calendar
from .database import transaction
from .management import owner
from .matchups import round_robin
from .models import STARTER_SLOTS
from .scoring import PlayerGameStats, TeamGameStats, score_player, score_team
from .service import FantasyServiceError, _current_season_row, _league_row, _manager_rows


@dataclass(frozen=True)
class Week:
    starts_at: datetime
    locks_at: datetime
    ends_at: datetime
    series: int
    games: int
    complete: bool
    closed: bool
    data: dict


@dataclass(frozen=True)
class Standings:
    name: str
    scoring: str
    totals: list
    rounds: list
    breakdowns: list
    table: list
    users: dict


def aggregate(slots, mode):
    return round(
        sum(
            sum(values) / (len(values) if mode == "normalized" else 1) for values in slots.values() if values
        ),
        3,
    )


def duel_table(users, rounds):
    # points, victoires, nuls, défaites, exemptions, différence et points marqués
    stats = {user: [0] * 7 for user in users}
    for week, duels in rounds:
        if not week.closed:
            continue
        for pair in duels:
            if len(pair) == 1:
                stats[pair[0][0]][4] += 1
                continue
            for (user, score), (_, opponent) in (pair, pair[::-1]):
                row = stats[user]
                row[0] += 3 if score > opponent else int(score == opponent)
                row[1 if score > opponent else 2 if score == opponent else 3] += 1
                row[5] = round(row[5] + score - opponent, 3)
                row[6] = round(row[6] + score, 3)
    return sorted(stats.items(), key=lambda item: tie_break(item[1]), reverse=True)


def closed_duels(board):
    """Conserver les identifiants Discord de fin de split, même après un remplacement."""
    return [pair for week, duels in board.rounds if week.closed for pair in duels if len(pair) == 2]


def tie_break(row):
    # Une exemption ne doit pas réduire les chances de titre dans un cycle partiel.
    played = sum(row[1:4]) or 1
    return tuple(Fraction(round(row[i] * 1000), 1000 * played) for i in (0, 5, 6))


def awards(board):
    """Distinctions partagées en cas d'égalité, sans bonus de points."""
    top = dict(board.totals)
    peaks, missed = {}, {}
    for week, _ in board.rounds:
        for mid, assets in week.data.items():
            user = board.users[int(mid)]
            score = round(sum(a["score"] for a in assets if a["slot"] != "BENCH"), 3)
            peaks[user] = max(score, peaks.get(user, score))
            optimal = sum(a["score"] for a in best_lineup(assets))
            missed[user] = round(missed.get(user, 0) + optimal - score, 3)

    def leaders(values):
        return [u for u, v in values.items() if v == max(values.values())]

    return {
        "Champion des duels": [u for u, r in board.table if tie_break(r) == tie_break(board.table[0][1])],
        "Meilleur total Fantasy": leaders(top),
        "Record sur une journée": leaders(peaks),
        "Coach · minimum de points perdus sur le banc": leaders({u: -v for u, v in missed.items()}),
    }


def medals(prizes, label=lambda u: f"<@{u}>"):
    return "\n".join(f"🏅 {title} · " + " et ".join(map(label, people)) for title, people in prizes.items())


def best_lineup(assets):
    """Toutes les compositions légales avec les huit joueurs de la semaine."""
    by_role = [[a for a in assets if a["role"] == slot.value] for slot in STARTER_SLOTS]
    team = [a for a in assets if a["slot"] == "TEAM"]
    valid = (list(group) + team for group in product(*by_role) if len({a["code"] for a in group}) >= 2)
    return max(valid, key=lambda group: sum(a["score"] for a in group), default=[])


def _weeks(conn, season):
    return conn.execute(
        text("""
        SELECT w.starts_at,w.locks_at,w.ends_at,count(DISTINCT m.id) AS series,count(g.id) AS games,
               bool_and(m.status='completed' AND m.games_expected>0 AND m.games_expected IS NOT NULL AND
                   m.games_expected=(SELECT count(*) FROM fantasy.game WHERE schedule_id=m.id))
                   AND w.ends_at<=now() AS complete
        FROM fantasy.play_week w JOIN fantasy.match_schedule m
          ON m.scheduled_at_utc>=w.starts_at AND m.scheduled_at_utc<w.ends_at
        LEFT JOIN fantasy.game g ON g.schedule_id=m.id
        WHERE w.locks_at>:start AND w.locks_at<=now() AND w.locks_at<coalesce(:end,'infinity'::timestamptz)
          AND m.status IN ('live','scheduled','completed')
        GROUP BY w.starts_at ORDER BY w.starts_at
    """),
        dict(start=season.starts_at, end=season.ends_at),
    ).all()


def corrections(conn, season):
    edits = defaultdict(dict)
    for r in conn.execute(
        text("""
        SELECT * FROM fantasy.stat_correction WHERE season_id=:season ORDER BY id
    """),
        dict(season=season.id),
    ):
        edits[r.game_id, r.kind, r.asset_id][r.field] = r.value
    return edits


def _open_scores(conn, season, mode, starts):
    if not starts:
        return {}
    edits = corrections(conn, season)
    assets = defaultdict(lambda: defaultdict(dict))
    rows = conn.execute(
        text("""
        WITH games AS (
            SELECT w.starts_at,g.id,g.duration_seconds
            FROM fantasy.play_week w JOIN fantasy.match_schedule m
              ON m.scheduled_at_utc>=w.starts_at AND m.scheduled_at_utc<w.ends_at
            JOIN fantasy.game g ON g.schedule_id=m.id
            WHERE w.starts_at=ANY(:starts) AND m.status IN ('live','completed')
        )
        SELECT w.starts_at,h.manager_id,h.id AS history,h.slot,h.player_id,h.team_id,
               coalesce(pro.handle,tm.name) AS name,
               coalesce(h.acquired_role,dp.draft_role,nullif(h.slot,'BENCH'),pro.role) AS role,
               coalesce(h.acquired_competition,dp.draft_competition,tm.competition_code,(
                   SELECT team.competition_code FROM fantasy.pro_player_team_history ph
                   JOIN fantasy.pro_team team ON team.id=ph.team_id
                   WHERE ph.player_id=h.player_id AND ph.valid_from<=coalesce(dp.picked_at,h.valid_from)
                     AND (ph.valid_until IS NULL OR ph.valid_until>coalesce(dp.picked_at,h.valid_from))
                   ORDER BY ph.valid_from DESC,ph.id DESC LIMIT 1
               )) AS code,
               dp.overall_pick, g.id AS game,p.player_id AS played,t.team_id AS played_team,
               p.kills,p.deaths,p.assists,p.cs,p.triple_kills,p.quadra_kills,p.penta_kills,
               t.won,t.barons,t.dragons,t.towers,t.first_blood,g.duration_seconds
        FROM fantasy.play_week w JOIN fantasy.roster_history h ON h.season_id=:season
          AND h.valid_from<w.locks_at AND (h.valid_until IS NULL OR h.valid_until>=w.locks_at)
        LEFT JOIN fantasy.pro_player pro ON pro.id=h.player_id
        LEFT JOIN fantasy.pro_team tm ON tm.id=h.team_id
        LEFT JOIN fantasy.draft d ON d.season_id=h.season_id
        LEFT JOIN fantasy.draft_pick dp ON dp.draft_id=d.id
          AND (dp.player_id=h.player_id OR dp.team_id=h.team_id)
        LEFT JOIN games g ON g.starts_at=w.starts_at
        LEFT JOIN fantasy.player_game_stats p ON p.game_id=g.id AND p.player_id=h.player_id
        LEFT JOIN fantasy.team_game_stats t ON t.game_id=g.id AND t.team_id=h.team_id
        WHERE w.starts_at=ANY(:starts)
        ORDER BY w.starts_at,h.id,g.id
    """),
        dict(starts=starts, season=season.id),
    )
    for r in rows:
        if not r.code:
            raise FantasyServiceError(f"Championnat historique introuvable pour {r.name}. Vérifie sa draft.")
        kind = "player" if r.player_id else "team"
        asset_id = r.player_id or r.team_id
        item = assets[r.starts_at][str(r.manager_id)].setdefault(
            r.history,
            dict(
                id=asset_id,
                kind=kind,
                slot=r.slot,
                role=r.role,
                name=r.name,
                code=r.code,
                pick=r.overall_pick,
                games=[],
            ),
        )
        if not r.played and not r.played_team:
            continue
        cls, scorer = (PlayerGameStats, score_player) if r.played else (TeamGameStats, score_team)
        fields = {k: getattr(r, k) for k in cls.__dataclass_fields__}
        fields.update(edits[r.game, kind, asset_id])
        item["games"].append([r.game, scorer(cls(**fields))])
    data = {}
    for start, managers in assets.items():
        data[start] = {m: list(items.values()) for m, items in managers.items()}
        for items in data[start].values():
            for asset in items:
                asset["score"] = aggregate({"points": [v for _, v in asset["games"]]}, mode)
    return data


def _build(conn, league, season, viewer=None, *, save=False, close=None):
    if league.status not in {"active", "finished"} or not season.starts_at:
        raise FantasyServiceError("Le classement sera disponible après le draft.")
    if season.scoring_rule_version != "riot_classic_v1":
        raise FantasyServiceError("Barème de cette saison non pris en charge.")
    users = {r.id: r.discord_user_id for r in _manager_rows(conn, league.id)}
    cycle = round_robin(list(users))
    reports = conn.execute(
        text("""
        SELECT * FROM fantasy.round_report WHERE season_id=:season ORDER BY number
    """),
        dict(season=season.id),
    ).all()
    saved = {r.starts_at: r for r in reports}
    live = {w.starts_at: w for w in _weeks(conn, season)}
    starts = list(saved) + [s for s in live if s not in saved and league.status == "active"]
    pending = [s for s in starts if s not in saved or not saved[s].closed_at]
    data = _open_scores(conn, season, league.scoring_mode, pending)
    totals = dict.fromkeys(users, 0.0)
    rounds, breakdowns = [], []
    mine = next((str(i) for i, user in users.items() if user == viewer), None)
    if close is not None and not 1 <= close <= len(starts):
        raise FantasyServiceError("Journée introuvable.")
    for number, start in enumerate(starts, 1):
        previous = saved.get(start)
        if previous and previous.closed_at:
            payload = previous.payload
            week = Week(
                start,
                datetime.fromisoformat(payload["lock"]),
                datetime.fromisoformat(payload["end"]),
                payload["series"],
                payload["games"],
                True,
                True,
                payload["assets"],
            )
        else:
            w = live.get(start)
            if not w:
                raise FantasyServiceError("Calendrier modifié. Vérifie les séries de cette journée.")
            assets = data.get(start, {})
            ready = bool(w.complete and all(len(assets.get(str(m), [])) == 9 for m in users))
            if close == number and not ready:
                raise FantasyServiceError(
                    "Clôture impossible avant la fin de semaine et l’import de toutes les manches."
                )
            # Ne jamais donner un numéro définitif en sautant une semaine encore susceptible de disparaître.
            if close == number and number > len(saved) + 1 and not previous:
                raise FantasyServiceError("Valide les journées précédentes dans l’ordre.")
            in_order = previous or all(w.closed or w.starts_at in saved for w, _ in rounds)
            frozen = (
                ready
                and bool(in_order)
                and (close == number or (save and not (previous and previous.reopened_by)))
            )
            week = Week(start, w.locks_at, w.ends_at, w.series, w.games, ready, frozen, assets)
            # Une semaine encore provisoire peut perdre sa dernière série lors d'un report.
            # Seules les journées validées ont besoin d'un résultat persistant.
            if frozen:
                payload = dict(
                    lock=w.locks_at.isoformat(),
                    end=w.ends_at.isoformat(),
                    series=w.series,
                    games=w.games,
                    assets=assets,
                )
                conn.execute(
                    text("""
                    INSERT INTO fantasy.round_report (season_id,starts_at,number,payload,closed_at)
                    VALUES (:season,:start,:n,CAST(:payload AS jsonb),CASE WHEN :done THEN clock_timestamp() END)
                    ON CONFLICT (season_id,starts_at) DO UPDATE SET payload=EXCLUDED.payload,
                        closed_at=EXCLUDED.closed_at WHERE fantasy.round_report.closed_at IS NULL
                """),
                    dict(season=season.id, start=start, n=number, payload=json.dumps(payload), done=frozen),
                )
        points = {
            i: round(sum(a["score"] for a in week.data.get(str(i), []) if a["slot"] != "BENCH"), 3)
            for i in users
        }
        for i in users:
            totals[i] += points[i]
        duels = [
            tuple((users[i], points[i]) for i in (pair.manager1_id, pair.manager2_id) if i is not None)
            for pair in cycle[(number - 1) % len(cycle)]
        ]
        rounds.append((week, duels))
        breakdowns.append(
            {
                a["slot"]: (len(a["games"]), a["score"])
                for a in week.data.get(mine, [])
                if a["slot"] != "BENCH" and a["games"]
            }
        )
    ranking = sorted(((users[i], round(totals[i], 3)) for i in users), key=lambda x: -x[1])
    return Standings(
        league.name,
        league.scoring_mode,
        ranking,
        rounds,
        breakdowns,
        duel_table(users.values(), rounds),
        users,
    )


def standings(*, league_id, guild_id, discord_user_id=None):
    with transaction() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        league = _league_row(conn, league_id, guild_id)
        check_view(conn, league, discord_user_id)
        return _build(
            conn,
            league,
            _current_season_row(conn, league_id),
            discord_user_id,
        )


def _protected(conn, league_id, guild_id, user):
    league = owner(conn, league_id, guild_id, user)
    if league.status != "active":
        raise FantasyServiceError("Une saison active est nécessaire.")
    conn.execute(text("SELECT pg_advisory_xact_lock_shared(20270117)"))
    return league, _current_season_row(conn, league_id)


def finalize(*, league_id, guild_id, discord_user_id, action, number=None):
    with transaction() as conn:
        league, season = _protected(conn, league_id, guild_id, discord_user_id)
        if action == "rouvrir":
            result = conn.execute(
                text("""
                UPDATE fantasy.round_report SET closed_at=NULL,reopened_by=:user
                WHERE season_id=:season AND number=:n AND closed_at IS NOT NULL
            """),
                dict(season=season.id, n=number, user=discord_user_id),
            )
            if not result.rowcount:
                raise FantasyServiceError("Cette journée n’est pas clôturée.")
            # Sous le verrou du calendrier, relire la journée comme si elle était
            # déjà rouverte. Toute erreur annule aussi la modification de closed_at.
            board = _build(conn, league, season)
            if not board.rounds[number - 1][0].complete:
                raise FantasyServiceError(
                    "Réouverture impossible. Vérifie les manches et les effectifs de cette journée."
                )
            record(conn, season.id, discord_user_id, "corrections", f"J{number} rouverte")
            conn.execute(
                text("""UPDATE fantasy.notice SET expires_at=now() WHERE season_id=:s
                AND (event_key=:key OR event_key LIKE :pattern) AND delivered_at IS NULL"""),
                dict(s=season.id, key=f"recap:{number}", pattern=f"revision:{number}:%"),
            )
            return "Journée rouverte. Elle reste provisoire jusqu’à validation manuelle."
        calendar = read_calendar(conn)
        if calendar.stale or calendar.backup:
            raise FantasyServiceError(
                "Validation suspendue. Attends la mise à jour des trois calendriers Leaguepedia."
            )
        if action == "valider":
            if not number:
                raise FantasyServiceError("Indique la journée à valider.")
            reopened = conn.execute(
                text("""SELECT reopened_by FROM fantasy.round_report
                WHERE season_id=:s AND number=:n AND closed_at IS NULL"""),
                dict(s=season.id, n=number),
            ).scalar()
            board = _build(conn, league, season, close=number)
            revision = record(conn, season.id, discord_user_id, "corrections", f"J{number} validée")
            if reopened:
                from .insights import recap

                announce(
                    conn,
                    league,
                    season,
                    f"revision:{number}:{revision}",
                    "✏️ **Résultats corrigés**\n" + recap(board, number - 1),
                    calendar.now + timedelta(days=7),
                )
            return f"Journée {number} figée."
        if action != "terminer":
            raise FantasyServiceError("Action inconnue.")
        board = _build(conn, league, season)
        if not board.rounds or not all(w.closed for w, _ in board.rounds):
            raise FantasyServiceError("Toutes les journées commencées doivent être clôturées.")
        winners = [u for u, row in board.table if tie_break(row) == tie_break(board.table[0][1])]
        prizes = awards(board)
        summary = dict(
            champions=winners, table=board.table, totals=board.totals, awards=prizes,
            duels=closed_duels(board),
            weekly={str(int(w.starts_at.timestamp())): [entry for pair in duels for entry in pair]
                    for w, duels in board.rounds if w.closed and w.games},
        )
        announce(
            conn,
            league,
            season,
            "awards",
            f"🏆 **{season.name} · Palmarès**\n" + medals(prizes),
            calendar.now + timedelta(days=30),
        )
        conn.execute(
            text("""
            INSERT INTO fantasy.season_archive (season_id,summary) VALUES (:id,CAST(:data AS jsonb))
        """),
            dict(id=season.id, data=json.dumps(summary)),
        )
        conn.execute(
            text("UPDATE fantasy.season SET ends_at=clock_timestamp() WHERE id=:id"), dict(id=season.id)
        )
        conn.execute(text("UPDATE fantasy.league SET status='finished' WHERE id=:id"), dict(id=league_id))
        conn.execute(
            text("""
            UPDATE fantasy.trade SET status='invalidated',resolved_at=now() WHERE season_id=:id AND status='pending'
        """),
            dict(id=season.id),
        )
        return f"🏆 **{season.name}** · " + " et ".join(f"<@{u}>" for u in winners)


def correct(*, league_id, guild_id, discord_user_id, game, asset, field, value, reason):
    """Correction locale à la Fantasy. Les données source des autres ligues ne changent pas."""
    with transaction() as conn:
        league, season = _protected(conn, league_id, guild_id, discord_user_id)
        board = _build(conn, league, season)
        matches = [
            (w, a)
            for w, _ in board.rounds
            for group in w.data.values()
            for a in group
            if a["name"].casefold() == asset.strip().casefold() and any(g == game for g, _ in a["games"])
        ]
        if len(matches) != 1:
            raise FantasyServiceError("Manche ou nom ambigu. Consulte le détail de la journée.")
        week, item = matches[0]
        if week.closed:
            raise FantasyServiceError("Rouvre cette journée avant de la corriger.")
        fields = PlayerGameStats if item["kind"] == "player" else TeamGameStats
        if field not in fields.__dataclass_fields__ or not 0 <= value <= 100000 or not reason.strip():
            raise FantasyServiceError("Champ, valeur ou motif invalide.")
        if field in {"won", "first_blood"} and value not in (0, 1):
            raise FantasyServiceError("Valeur attendue de 0 ou 1.")
        conn.execute(
            text("""
            INSERT INTO fantasy.stat_correction (season_id,game_id,kind,asset_id,field,value,author_id,reason)
            VALUES (:season,:game,:kind,:asset,:field,:value,:author,:reason)
        """),
            dict(
                season=season.id,
                game=game,
                kind=item["kind"],
                asset=item["id"],
                field=field,
                value=value,
                author=discord_user_id,
                reason=reason.strip(),
            ),
        )
        record(
            conn,
            season.id,
            discord_user_id,
            "corrections",
            f"Manche nº {game} · {item['name']} · {field} → {value} · {reason.strip()}",
        )
        return "Correction enregistrée pour cette ligue. Le classement tient compte de la nouvelle valeur."
