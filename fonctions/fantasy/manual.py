"""Rattrapage d'une manche réelle depuis un relevé vérifié par l'exploitant."""

from datetime import datetime, timedelta
from sqlalchemy import text
from .database import transaction
from .models import Competition
from .providers.base import ProviderGame, ProviderPlayerGameStats, ProviderTeamGameStats
from .providers.leaguepedia import ROLE_MAP
from .results import _save_game
from .sync import FantasySyncError


def missing_games():
    with transaction() as conn:
        return [
            dict(r._mapping)
            for r in conn.execute(
                text("""
            SELECT m.external_id AS series,m.team1_label,m.team2_label,m.games_expected,
                array_remove(array_agg(g.game_number),NULL) AS imported
            FROM fantasy.match_schedule m LEFT JOIN fantasy.game g ON g.schedule_id=m.id
            WHERE m.status='completed' AND m.external_id NOT LIKE 'riot:%'
            GROUP BY m.id HAVING count(g.id)<m.games_expected ORDER BY m.scheduled_at_utc""")
            )
        ]


def supplement(data, author, reason, commit=False):
    def require(ok, message):
        if not ok:
            raise FantasySyncError(message)

    def numbers(row, keys):
        values = [row[k] for k in keys.split()]
        require(all(type(v) is int and 0 <= v <= 10000 for v in values), "Statistique entière hors limites.")
        return values

    with transaction() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(20270117)"))
        match = conn.execute(
            text("""SELECT * FROM fantasy.match_schedule WHERE external_id=:key
            AND status='completed' AND games_expected>0 AND external_id NOT LIKE 'riot:%'"""),
            dict(key=data["series"]),
        ).first()
        require(match and reason.strip() and author > 0, "Série terminée, auteur et motif nécessaires.")
        n, duration = numbers(data, "number duration")
        require(1 <= n <= match.games_expected and duration > 0, "Numéro ou durée incorrect.")
        start = datetime.fromisoformat(data["start"].replace("Z", "+00:00"))
        require(
            start.tzinfo and abs(start - match.scheduled_at_utc) <= timedelta(hours=12),
            "Date hors de la série.",
        )
        teams, players = [], []
        for side in data["teams"]:
            ref = side["id"]
            require(type(side["won"]) is bool and type(side["first_blood"]) is bool, "Booléen attendu.")
            teams.append(
                ProviderTeamGameStats(
                    ref, side["won"], *numbers(side, "barons dragons towers"), side["first_blood"]
                )
            )
            require(len(side["players"]) == 5, "Cinq joueurs par équipe.")
            for p in side["players"]:
                require(p["id"].strip() and p["role"].lower() in ROLE_MAP, "Identité ou poste manquant.")
                players.append(
                    ProviderPlayerGameStats(
                        p["id"],
                        ref,
                        *numbers(p, "kills deaths assists cs triple quadra penta"),
                        raw={"role": p["role"]},
                    )
                )
        require(
            len(teams) == 2
            and len({p.player_external_id for p in players}) == 10
            and {t.team_external_id for t in teams} == {match.team1_label, match.team2_label}
            and sum(t.won for t in teams) == 1
            and sum(t.first_blood for t in teams) <= 1,
            "Équipes, joueurs ou vainqueur invalides.",
        )
        game = ProviderGame(
            f"manual:{match.id}:{n}",
            Competition(match.competition_code),
            "manual",
            match.external_id,
            n,
            start,
            start + timedelta(seconds=duration),
            duration,
            next(t.team_external_id for t in teams if t.won),
            players,
            teams,
        )
        with conn.begin_nested() as trial:
            require(_save_game(conn, game), "Cette manche existe déjà.")
            gid = conn.execute(
                text("SELECT id FROM fantasy.game WHERE external_game_id=:key"),
                dict(key=game.external_game_id),
            ).scalar_one()
            conn.execute(
                text("INSERT INTO fantasy.manual_import(game_id,author_id,reason) VALUES (:g,:u,:r)"),
                dict(g=gid, u=author, r=reason),
            )
            if not commit:
                trial.rollback()
        return f"{match.external_id} · manche {n} · {game.winner_team_external_id} · " + (
            "enregistrée" if commit else "simulation, aucune manche conservée"
        )


if __name__ == "__main__":
    import argparse, json
    from pathlib import Path

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", nargs="?", type=Path)
    cli.add_argument("--auteur", type=int, default=0)
    cli.add_argument("--motif", default="")
    cli.add_argument("--confirmer", action="store_true")
    args = cli.parse_args()
    if args.file:
        print(
            supplement(
                json.loads(args.file.read_text(encoding="utf-8")), args.auteur, args.motif, args.confirmer
            )
        )
    else:
        print(json.dumps(missing_games(), indent=2, ensure_ascii=False))
