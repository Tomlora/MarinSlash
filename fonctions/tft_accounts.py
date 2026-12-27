"""Le tracker LoL décide des inscriptions. TFT conserve ses propres clés et résultats."""
import json

from sqlalchemy import text


def ensure_schema(engine):
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE trackertft ADD COLUMN IF NOT EXISTS tracker_id BIGINT, "
                          "ADD COLUMN IF NOT EXISTS pending_recap JSONB"))
        conn.execute(text("""CREATE UNIQUE INDEX IF NOT EXISTS trackertft_tracker_id
                             ON trackertft (tracker_id)"""))
        conn.execute(text("""ALTER TABLE trackertft_stats
                             ADD COLUMN IF NOT EXISTS played_at TIMESTAMPTZ,
                             ALTER COLUMN dmg DROP NOT NULL"""))
        conn.execute(text("""CREATE INDEX IF NOT EXISTS trackertft_stats_history
                             ON trackertft_stats (joueur, "set", played_at DESC)"""))


def accounts(engine, guild_id=None):
    """Inclure les comptes LoL avant même leur première synchronisation TFT."""
    query = """
        SELECT l.id_compte AS tracker_id, l.server_id, m.league_tft AS tft_enabled,
               l.puuid AS lol_puuid,
               l.riot_id, l.riot_tagline, l.riot_id || '#' || l.riot_tagline AS name,
               l."R", l."G", l."B", t.id_compte AS tft_id, NULLIF(btrim(t.puuid), '') AS tft_puuid,
               t.id AS last_match, t.pending_recap, s."index" IS NULL AS needs_initial_sync,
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


def link_account(engine, tracker_id, tft_puuid, *, lol_puuid):
    """Mémoriser le PUUID TFT et indiquer s'il reste à initialiser le suivi."""
    if not isinstance(tft_puuid, str) or not tft_puuid.strip():
        raise ValueError("PUUID TFT manquant.")
    with engine.begin() as conn:
        params = {"tracker": tracker_id, "puuid": tft_puuid}
        # Deux passages simultanés ne doivent pas initialiser deux fois le même joueur.
        current = conn.scalar(text("SELECT puuid FROM tracker WHERE id_compte=:tracker FOR UPDATE"), params)
        if not current or current != lol_puuid:
            raise ValueError("Le compte LoL a changé pendant la synchronisation TFT.")
        rows = conn.execute(text("""
            SELECT id_compte, tracker_id, NULLIF(btrim(puuid), '') AS puuid FROM trackertft
            WHERE tracker_id=:tracker OR puuid=:puuid FOR UPDATE
        """), params).all()
        if not rows:
            conn.execute(text("""
                INSERT INTO trackertft ("index", id, puuid, tracker_id)
                VALUES (:key, '0', :puuid, :tracker)
            """), {**params, "key": f"lol:{tracker_id}"})
            return True

        row = rows[0]
        if (len(rows) != 1 or row.tracker_id not in (None, tracker_id)
                or row.puuid not in (None, tft_puuid)):
            raise ValueError("Compte TFT déjà associé à un autre compte Riot.")
        conn.execute(text("""
            UPDATE trackertft SET tracker_id=:tracker, puuid=:puuid WHERE id_compte=:id
        """), {**params, "id": row.id_compte})
        return not conn.scalar(text('SELECT 1 FROM suivitft WHERE "index"=:id'), {"id": row.id_compte})


def initialize_tracking(engine, tracker_id, tft_puuid, last_match, profile):
    """Le premier relevé est silencieux. Un historique existant garde son curseur."""
    with engine.begin() as conn:
        row = conn.execute(text("""
            SELECT id_compte, id FROM trackertft
            WHERE tracker_id=:tracker AND btrim(puuid)=:puuid FOR UPDATE
        """), {"tracker": tracker_id, "puuid": tft_puuid}).one()
        if conn.scalar(text('SELECT 1 FROM suivitft WHERE "index"=:id'), {"id": row.id_compte}):
            return
        if last_match and row.id in (None, "", "0"):
            conn.execute(text("UPDATE trackertft SET id=:match WHERE id_compte=:id"),
                         {"match": last_match, "id": row.id_compte})
        conn.execute(text("""
            INSERT INTO suivitft ("index", "LP", tier, rank)
            VALUES (:id, :lp, :tier, :rank)
        """), {"id": row.id_compte, "lp": profile.get("leaguePoints", 0),
               "tier": profile.get("tier", "Non-classe"), "rank": profile.get("rank", "0")})


def saved_placements(engine, player, matches):
    """Réutiliser les lots déjà importés si Riot s'est interrompu pendant le rattrapage."""
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT match_id, top FROM trackertft_stats
            WHERE joueur=:id AND match_id=ANY(:matches) AND top IS NOT NULL
        """), dict(id=player.tft_id, matches=matches))
        return dict(rows.all())


def prepare_recap(engine, player, games, pending=None):
    """Valider un lot sans avancer le curseur. Seul le dernier lot prépare l'annonce."""
    params = dict(id=player.tft_id, tracker=player.tracker_id, puuid=player.tft_puuid)
    with engine.begin() as conn:
        current = conn.execute(text("""
            SELECT id, pending_recap FROM trackertft
            WHERE id_compte=:id AND tracker_id=:tracker AND btrim(puuid)=:puuid FOR UPDATE
        """), params).one_or_none()
        if not current or current.id != player.last_match or current.pending_recap:
            return False

        # Les colonnes facultatives de Riot varient selon le set (items, itemNames, style…).
        # Garder les colonnes installées sans rendre le suivi tributaire des nouvelles.
        columns = {}
        for game in games:
            keys = dict(joueur=player.tft_id, match_id=game.match_id)
            if conn.scalar(text("""
                SELECT 1 FROM trackertft_stats WHERE joueur=:joueur AND match_id=:match_id
            """), keys):
                continue
            conn.execute(text("""
                INSERT INTO trackertft_stats
                    (joueur, match_id, mode, top, gold, level, dmg, last_round, "set", played_at)
                VALUES (:joueur, :match_id, :mode, :top, :gold, :level, :dmg, :last_round, :set, :played_at)
            """), {**keys, **game.stats})
            # La même connexion conserve les trois écritures dans la transaction du lot.
            for table, frame in (("trackertft_traits", game.traits), ("trackertft_mobs", game.units)):
                if not frame.empty:
                    if table not in columns:
                        columns[table] = set(conn.execute(text(f"SELECT * FROM {table} LIMIT 0")).keys())
                    frame.loc[:, frame.columns.isin(columns[table])].assign(
                        joueur=player.tft_id, id=game.match_id
                    ).to_sql(
                        table, con=conn, if_exists="append", index=True, method="multi"
                    )
        if pending is not None:
            conn.execute(text("""
                UPDATE trackertft SET pending_recap=CAST(:pending AS jsonb) WHERE id_compte=:id
            """), dict(id=player.tft_id, pending=json.dumps(pending)))
        return True


def still_pending(engine, player):
    """Un autre processus a pu livrer ce récap entre la lecture des comptes et la prise du bail."""
    with engine.connect() as conn:
        return conn.scalar(text("""
            SELECT 1 FROM trackertft
            WHERE id_compte=:id AND tracker_id=:tracker AND btrim(puuid)=:puuid
              AND pending_recap->>'match_id'=:match
        """), dict(id=player.tft_id, tracker=player.tracker_id, puuid=player.tft_puuid,
                   match=player.pending_recap["match_id"]))


def confirm_recap(engine, player, pending):
    """Valider le rang et le dernier match ensemble après l’envoi à Discord."""
    params = dict(id=player.tft_id, tracker=player.tracker_id, puuid=player.tft_puuid,
                  match=pending["match_id"])
    with engine.begin() as conn:
        changed = conn.execute(text("""
            UPDATE trackertft SET id=:match, pending_recap=NULL
            WHERE id_compte=:id AND tracker_id=:tracker AND btrim(puuid)=:puuid
              AND pending_recap->>'match_id'=:match
        """), params)
        if changed.rowcount != 1:
            raise ValueError("Le récap TFT en attente a changé.")
        updated = conn.execute(text("""
            UPDATE suivitft SET tier=:tier, rank=:rank, "LP"=:lp WHERE "index"=:id
        """), dict(id=player.tft_id, **pending["rank"]))
        if updated.rowcount != 1:
            raise ValueError("Classement TFT manquant.")
