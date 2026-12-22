"""Rencontres antérieures du compte suivi, calculées une fois à la sauvegarde."""
import json


# Les combats sont indexés par PUUID. Les multiples combats du même match
# représentent une seule rencontre, toujours du point de vue du compte suivi.
BY_PUUID = """
    SELECT f.match_id, p.slot, bool_and(f.team = 'Allié') AS together, false AS by_name
    FROM match_teamfight_damage f
    JOIN lobby p ON p.puuid = f.puuid
    JOIN history h ON h.match_id = f.match_id
    WHERE f.analyzed_puuid = :tracked AND f.puuid = ANY(:puuids)
    GROUP BY f.match_id, p.slot
    HAVING min(f.team) = max(f.team) AND min(f.team) IN ('Allié', 'Ennemi')
"""

# Les anciennes feuilles de match ne portent pas de PUUID. Ne jamais associer
# un nom réutilisé à un autre compte si la partie a des identifiants Riot.
NO_IDENTITIES = """
    AND NOT EXISTS (
        SELECT 1 FROM match_teamfight_damage f
        WHERE f.match_id = me.match_id AND f.analyzed_puuid = :tracked
    )
"""

HISTORY_SQL = """
    WITH lobby AS (
        SELECT * FROM jsonb_to_recordset(CAST(:lobby AS jsonb))
        AS p(slot integer, puuid text, account text)
    ), history AS (
        SELECT m.match_id, min(m.date) AS played, bool_and(m.victoire) AS won,
               CASE WHEN min(m.id_participant) = max(m.id_participant)
                    THEN min(m.id_participant) END AS id_participant
        FROM matchs m
        WHERE m.joueur = :joueur AND m.mode = 'RANKED' AND m.match_id <> :match_id
          AND m.date < (
              SELECT min(date) FROM matchs
              WHERE joueur = :joueur AND match_id = :match_id AND mode = 'RANKED'
          )
        GROUP BY m.match_id
        HAVING bool_and(m.victoire) = bool_or(m.victoire)
    ), names AS (
        SELECT m.match_id, lower(m.joueur) AS account, min(m.team) AS team
        FROM match_participant m JOIN history h ON h.match_id = m.match_id
        WHERE lower(m.joueur) = ANY(:accounts) AND m.team IN ('allie', 'ennemi')
        GROUP BY m.match_id, lower(m.joueur) HAVING count(*) = 1
    ), meetings AS (
        {identified}
        SELECT me.match_id, p.slot, me.team = other.team AS together, true AS by_name
        FROM names me JOIN names other ON me.match_id = other.match_id
        JOIN lobby p ON p.account = other.account
        WHERE me.account = :account
        {unidentified}
    )
    SELECT slot, max(played) AS last_seen, count(*) AS total,
           count(*) FILTER (WHERE together AND won) AS ally_wins,
           count(*) FILTER (WHERE together AND NOT won) AS ally_losses,
           count(*) FILTER (WHERE NOT together AND won) AS enemy_wins,
           count(*) FILTER (WHERE NOT together AND NOT won) AS enemy_losses,
           count(*) FILTER (WHERE by_name) AS by_name,
           jsonb_agg(jsonb_build_object(
               'match_id', match_id, 'id_participant', id_participant,
               'date', played, 'won', won, 'together', together
           ) ORDER BY played DESC, match_id DESC) AS games
    FROM meetings JOIN history USING (match_id)
    GROUP BY slot ORDER BY total DESC, last_seen DESC, slot
"""


def snapshot_encounters(match, read):
    """Conserver les parties du bilan, sans sauvegarder les PUUID."""
    ids = match.thisPuuidListe
    if not match.puuid or ids.count(match.puuid) != 1:
        return None
    names = [f"{name}#{tag}" if name and tag else ""
             for name, tag in zip(match.thisRiotIdListe, match.thisRiotTagListe)]
    if len(names) != len(ids) or len(ids) != 10:
        return None
    keys = [name.lower() for name in names]
    tracked = ids.index(match.puuid)
    lobby = [
        {"slot": i, "puuid": puuid, "account": keys[i]}
        for i, puuid in enumerate(ids)
        if i != tracked and puuid and ids.count(puuid) == 1 and keys[i] and keys.count(keys[i]) == 1
    ]
    if not lobby:
        return None
    has_ids = read("SELECT to_regclass('public.match_teamfight_damage') IS NOT NULL AS available", {})[0]["available"]
    sql = HISTORY_SQL.format(
        identified=BY_PUUID + " UNION ALL " if has_ids else "",
        unidentified=NO_IDENTITIES if has_ids else "",
    )
    rows = read(sql, {
        "match_id": match.last_match, "joueur": int(match.id_compte),
        "tracked": match.puuid, "account": keys[tracked] if keys.count(keys[tracked]) == 1 and keys[tracked] else None,
        "lobby": json.dumps(lobby), "puuids": [p["puuid"] for p in lobby], "accounts": keys,
    })
    players = []
    for row in rows:
        name = names[int(row["slot"])]
        games = row["games"]
        counts = {k: int(v) for k, v in row.items() if k not in ("slot", "games")}
        players.append({"name": name, **counts, "games": json.loads(games) if isinstance(games, str) else games})
    return {"tracked": names[tracked], "players": players}
