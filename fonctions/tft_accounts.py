"""Le tracker LoL décide des inscriptions. TFT conserve ses propres clés et résultats."""
from sqlalchemy import text


def ensure_schema(engine):
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE trackertft ADD COLUMN IF NOT EXISTS tracker_id BIGINT"))
        conn.execute(text("""CREATE UNIQUE INDEX IF NOT EXISTS trackertft_tracker_id
                             ON trackertft (tracker_id)"""))


def accounts(engine, guild_id=None):
    """Inclure les comptes LoL avant même leur première synchronisation TFT."""
    query = """
        SELECT l.id_compte AS tracker_id, l.server_id, m.league_tft AS tft_enabled,
               l.puuid AS lol_puuid,
               l.riot_id, l.riot_tagline, l.riot_id || '#' || l.riot_tagline AS name,
               l."R", l."G", l."B", t.id_compte AS tft_id, t.puuid, t.id AS last_match,
               s.tier, s.rank, s."LP"
        FROM tracker l
        INNER JOIN channels_module m ON m.server_id = l.server_id
        LEFT JOIN trackertft t ON t.tracker_id = l.id_compte
        LEFT JOIN suivitft s ON s."index" = t.id_compte
        WHERE l.activation AND NOT COALESCE(l.banned, false)
          AND m.activation AND m.league_ranked
    """
    params = {}
    if guild_id is not None:
        query += " AND l.server_id = :guild"
        params["guild"] = int(guild_id)
    with engine.connect() as conn:
        return conn.execute(text(query + " ORDER BY l.riot_id, l.riot_tagline"), params).all()


def find_account(players, name):
    riot_id, _, tag = name.replace(" ", "").partition("#")
    matches = [p for p in players if p.riot_id.lower() == riot_id.lower()
               and (not tag or p.riot_tagline.upper() == tag.upper())]
    if not matches:
        raise ValueError(f"Compte {name} introuvable dans le suivi LoL de ce serveur.")
    if len(matches) > 1:
        raise ValueError("Plusieurs comptes portent ce nom. Précise le tag au format Pseudo#TAG.")
    if matches[0].tft_id is None:
        if not matches[0].tft_enabled:
            raise ValueError("Le module TFT est désactivé sur ce serveur.")
        raise ValueError("Ce compte est suivi. La première synchronisation TFT est en attente.")
    return matches[0]


def link_account(engine, tracker_id, puuid, last_match, profile):
    """Réutiliser l'identifiant historique TFT uniquement sur correspondance du PUUID TFT."""
    with engine.begin() as conn:
        params = {"tracker": tracker_id, "puuid": puuid}
        # Deux passages simultanés ne doivent pas initialiser deux fois le même joueur.
        conn.execute(text("SELECT id_compte FROM tracker WHERE id_compte=:tracker FOR UPDATE"), params)
        row = conn.execute(text("""
            SELECT id_compte, tracker_id, puuid FROM trackertft
            WHERE tracker_id=:tracker OR puuid=:puuid FOR UPDATE
        """), params).one_or_none()
        if row is None:
            tft_id = conn.execute(text("""
                INSERT INTO trackertft ("index", id, puuid, tracker_id)
                VALUES (:key, :match, :puuid, :tracker) RETURNING id_compte
            """), {**params, "key": f"lol:{tracker_id}", "match": last_match or "0"}).scalar_one()
        else:
            if row.tracker_id not in (None, tracker_id) or row.puuid != puuid:
                raise ValueError("Compte TFT déjà associé à un autre compte Riot.")
            tft_id = row.id_compte
            conn.execute(text("""
                UPDATE trackertft SET tracker_id=:tracker WHERE id_compte=:id
            """), {"tracker": tracker_id, "id": tft_id})

        conn.execute(text("""
            INSERT INTO suivitft ("index", "LP", tier, rank)
            SELECT :id, :lp, :tier, :rank
            WHERE NOT EXISTS (SELECT 1 FROM suivitft WHERE "index"=:id)
        """), {"id": tft_id, "lp": profile.get("leaguePoints", 0),
               "tier": profile.get("tier", "Non-classe"), "rank": profile.get("rank", "0")})
