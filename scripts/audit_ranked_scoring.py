"""Compare les notes Ranked v5.0 archivées au barème v5.1, en lecture seule."""
import os
from pathlib import Path
from runpy import run_path

import pandas as pd
from sqlalchemy import create_engine, text


# Charger uniquement la courbe pure, sans initialiser le bot ni ses connexions.
CURVES = Path(__file__).resolve().parents[1] / "fonctions" / "match" / "scoring_curves.py"
calibrate_ranked = run_path(str(CURVES))["calibrate_ranked"]

# Un seul récap par match. L'index local est réordonné selon le compte suivi.
# La jointure retrouve le profil et la durée sans exporter les identités.
QUERY = text("""
    WITH games AS (
        SELECT DISTINCT ON (m.match_id) m.match_id, m.datetime, r.data->'scores' AS scores
        FROM matchs m JOIN match_recap_details r USING (match_id, joueur)
        WHERE m.mode = 'RANKED' AND r.data#>>'{scores,0,scoring_version}' = '5.0'
        ORDER BY m.match_id, m.joueur
    )
    SELECT dense_rank() OVER (ORDER BY g.datetime, g.match_id) AS game,
           g.datetime::date AS day, d.role, d.profile, d.game_minutes AS minutes,
           (s->>'score')::float AS original, (s->>'statistical_score')::float AS stats,
           (s->>'contribution_score')::float AS contribution
    FROM games g CROSS JOIN LATERAL jsonb_array_elements(g.scores) s
    JOIN match_player_scoring_data d ON d.match_id = g.match_id
        AND d.riot_id = s->>'riot_id' AND d.riot_tag = s->>'riot_tag'
        AND d.champion = s->>'champion' AND d.role = s->>'role'
    WHERE s->>'scoring_version' = '5.0' AND (s->>'scoring_supported')::boolean
""")


def report(label, rows):
    if rows.empty:
        return
    for version, scores in [('5.0', rows.original), ('5.1', rows.simulated)]:
        rates = [scores.ge(7), scores.gt(7), scores.ge(8), scores.ge(9)]
        print(f"{label:<19} {version} {len(scores):6d} {scores.mean():6.2f}",
              *(f"{rate.mean():7.2%}" for rate in rates))


def main():
    engine = create_engine(os.environ['API_SQL'], connect_args={
        "options": "-c default_transaction_read_only=on -c statement_timeout=30000",
        "connect_timeout": 6,
    })
    with engine.connect() as conn:
        rows = pd.DataFrame(conn.execute(QUERY).mappings().all())
    if rows.empty:
        raise SystemExit("Aucun récap Ranked v5.0 exploitable.")
    rows = rows.dropna().groupby('game').filter(
        lambda g: len(g) == 10 and g.role.nunique() == 5 and g.role.value_counts().max() == 2)
    if rows.empty:
        raise SystemExit("Aucune partie complète avec deux joueurs par rôle.")

    # Les deux composantes v5.0 ont été sauvegardées au centième.
    rows['simulated'] = [
        round(calibrate_ranked(.7*r.stats + .3*r.contribution, r.role, r.profile, r.minutes)[0], 1)
        for r in rows.itertuples()
    ]
    print(f"{rows.game.nunique()} parties du {rows.day.min()} au {rows.day.max()}. Simulation v5.1 approximative.")
    best = rows.groupby('game')[['original', 'simulated']].max()
    print(f"Aucune note à 7 ou plus dans {best.original.lt(7).sum()} parties en v5.0 "
          f"et {best.simulated.lt(7).sum()} en v5.1.")
    print(f"{'Groupe':<19}   v      N    Moy    >= 7     > 7    >= 8    >= 9")
    report("Ensemble", rows)
    for role, group in rows.groupby('role'):
        report(role, group)
    report("20 min ou moins", rows[rows.minutes <= 20])
    report("Plus de 35 min", rows[rows.minutes > 35])
    if rows.game.nunique() > 500:
        recent = rows.game.isin(sorted(rows.game.unique())[500:])
        report("500 premières", rows[~recent])
        report("Suivantes", rows[recent])


if __name__ == "__main__":
    main()
