"""Le tracker LoL décide des inscriptions. TFT conserve ses propres clés et résultats."""
import json

from sqlalchemy import text


def ensure_schema(engine):
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE trackertft ADD COLUMN IF NOT EXISTS tracker_id BIGINT, "
                          "ADD COLUMN IF NOT EXISTS pending_recap JSONB"))
        conn.execute(text("""CREATE UNIQUE INDEX IF NOT EXISTS trackertft_tracker_id
                             ON trackertft (tracker_id)"""))


def accounts(engine, guild_id=None):
    """Inclure les comptes LoL avant même leur première synchronisation TFT."""
    query = """
        SELECT l.id_compte AS tracker_id, l.server_id, m.league_tft AS tft_enabled,
               l.puuid AS lol_puuid,
               l.riot_id, l.riot_tagline, l.riot_id || '#' || l.riot_tagline AS name,
               l."R", l."G", l."B", t.id_compte AS tft_id, t.puuid AS tft_puuid,
               t.id AS last_match, t.pending_recap,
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


def link_account(engine, tracker_id, tft_puuid, last_match, profile, *, lol_puuid):
    """Réutiliser l'identifiant historique TFT uniquement sur correspondance du PUUID TFT."""
    if not tft_puuid:
        raise ValueError("PUUID TFT manquant.")
    with engine.begin() as conn:
        params = {"tracker": tracker_id, "puuid": tft_puuid}
        # Deux passages simultanés ne doivent pas initialiser deux fois le même joueur.
        current = conn.scalar(text("SELECT puuid FROM tracker WHERE id_compte=:tracker FOR UPDATE"), params)
        if not current or current != lol_puuid:
            raise ValueError("Le compte LoL a changé pendant la synchronisation TFT.")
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
            if row.tracker_id not in (None, tracker_id) or row.puuid != tft_puuid:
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


def prepare_recap(engine, player, games, pending):
    """Enregistrer tout le lot et le message à livrer, sans avancer le dernier match annoncé."""
    params = dict(id=player.tft_id, tracker=player.tracker_id, puuid=player.tft_puuid)
    with engine.begin() as conn:
        current = conn.execute(text("""
            SELECT id, pending_recap FROM trackertft
            WHERE id_compte=:id AND tracker_id=:tracker AND puuid=:puuid FOR UPDATE
        """), params).one_or_none()
        if not current or current.id != player.last_match or current.pending_recap:
            return False

        for game in games:
            keys = dict(joueur=player.tft_id, match_id=game.match_id)
            if conn.scalar(text("""
                SELECT 1 FROM trackertft_stats WHERE joueur=:joueur AND match_id=:match_id
            """), keys):
                continue
            conn.execute(text("""
                INSERT INTO trackertft_stats
                    (joueur, match_id, mode, top, gold, level, dmg, last_round, "set")
                VALUES (:joueur, :match_id, :mode, :top, :gold, :level, :dmg, :last_round, :set)
            """), {**keys, **game.stats})
            # La même connexion conserve les trois écritures dans la transaction du lot.
            for table, frame in (("trackertft_traits", game.traits), ("trackertft_mobs", game.units)):
                if not frame.empty:
                    frame.assign(joueur=player.tft_id, id=game.match_id).to_sql(
                        table, con=conn, if_exists="append", index=True, method="multi"
                    )
        conn.execute(text("""
            UPDATE trackertft SET pending_recap=CAST(:pending AS jsonb) WHERE id_compte=:id
        """), dict(id=player.tft_id, pending=json.dumps(pending)))
        return True


def confirm_recap(engine, player, pending):
    """Valider le rang et le dernier match ensemble après l’envoi à Discord."""
    params = dict(id=player.tft_id, tracker=player.tracker_id, puuid=player.tft_puuid,
                  match=pending["match_id"])
    with engine.begin() as conn:
        changed = conn.execute(text("""
            UPDATE trackertft SET id=:match, pending_recap=NULL
            WHERE id_compte=:id AND tracker_id=:tracker AND puuid=:puuid
              AND pending_recap->>'match_id'=:match
        """), params)
        if changed.rowcount != 1:
            raise ValueError("Le récap TFT en attente a changé.")
        updated = conn.execute(text("""
            UPDATE suivitft SET tier=:tier, rank=:rank, "LP"=:lp WHERE "index"=:id
        """), dict(id=player.tft_id, **pending["rank"]))
        if updated.rowcount != 1:
            raise ValueError("Classement TFT manquant.")
