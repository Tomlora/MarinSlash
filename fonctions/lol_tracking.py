"""Reprise chronologique du suivi LoL. Aucun verrou SQL pendant les appels réseau."""
import asyncio
from collections import Counter
import io
import json
import re

import interactions
from sqlalchemy import text

from fonctions import reliability
from fonctions.reliability import Incident


def ensure_schema(engine):
    with engine.begin() as conn:
        if not conn.scalar(text("SELECT to_regclass('marin_lol_outbox')")):
            conn.execute(text("SELECT pg_advisory_xact_lock(20270183)"))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS marin_lol_outbox (
                    account_id bigint PRIMARY KEY, guild_id bigint NOT NULL, puuid text NOT NULL,
                    previous_id text NOT NULL, games text[] NOT NULL, processed integer NOT NULL DEFAULT 0,
                    payload jsonb, image bytea
                )
            """))


class Batch:
    """Le lot est figé dès sa découverte, même si d'autres parties arrivent entre-temps."""

    def __init__(self, run, player):
        self.engine = run.engine
        self.params = dict(run.params, puuid=player.puuid, previous=str(player.id or 0))

    def guard(self, conn):
        # Vérifier le propriétaire du bail et l'inscription avant chaque écriture ou envoi.
        if not conn.scalar(text("""
            SELECT true FROM marin_sync WHERE guild_id=:guild AND source='lol'
              AND account_id=:account AND token=:token FOR UPDATE
        """), self.params):
            raise Incident("other", operation="contrôle repris par une autre tâche")
        row = conn.execute(text("""
            SELECT t.banned FROM tracker t JOIN channels_module m ON t.server_id=m.server_id
             WHERE t.id_compte=:account AND t.server_id=:guild AND t.puuid=:puuid
               AND coalesce(t.id::text,'0')=:previous AND t.activation AND m.activation AND m.league_ranked
             FOR UPDATE OF t
        """), self.params).first()
        if row is None:
            raise Incident("other", operation="inscription ou dernière partie modifiée")
        return row.banned

    def load(self):
        with self.engine.begin() as conn:
            self.guard(conn)
            conn.execute(text("""
                DELETE FROM marin_lol_outbox WHERE account_id=:account AND
                  (puuid<>:puuid OR guild_id<>:guild OR previous_id<>:previous)
            """), self.params)
            return conn.execute(text("""
                SELECT games,processed,payload,image FROM marin_lol_outbox WHERE account_id=:account
            """), self.params).first()

    def start(self, games):
        with self.engine.begin() as conn:
            self.guard(conn)
            conn.execute(text("""
                INSERT INTO marin_lol_outbox (account_id,guild_id,puuid,previous_id,games)
                VALUES (:account,:guild,:puuid,:previous,:games)
            """), dict(self.params, games=games))

    def saved(self, games, name, tag):
        with self.engine.begin() as conn:
            self.guard(conn)
            conn.execute(text("""
                UPDATE tracker SET riot_id=:name, riot_tagline=:tag WHERE id_compte=:account
                  AND (riot_id IS DISTINCT FROM :name OR riot_tagline IS DISTINCT FROM :tag)
            """), dict(self.params, name=name, tag=tag))
            return {row.match_id: row for row in conn.execute(text("""
                SELECT match_id,mode,victoire FROM matchs WHERE joueur=:account AND match_id=ANY(:games)
            """), dict(self.params, games=games))}

    def checkpoint(self, count, payload=None, image=None):
        with self.engine.begin() as conn:
            banned = self.guard(conn)
            conn.execute(text("""
                UPDATE marin_lol_outbox SET processed=:count, payload=CAST(:data AS jsonb), image=:image
                 WHERE account_id=:account
            """), dict(self.params, count=count, data=json.dumps(payload) if payload else None, image=image))
            return banned

    def confirm(self, last):
        with self.engine.begin() as conn:
            self.guard(conn)
            conn.execute(text("""
                UPDATE tracker SET id=:last, spec_send=false WHERE id_compte=:account
            """), dict(self.params, last=last))
            conn.execute(text("DELETE FROM marin_lol_outbox WHERE account_id=:account"), self.params)


def recap(games, saved, name, tag, rendered):
    embed, mode, file, components = rendered
    payload, image = {}, None
    if embed:
        payload["embeds"] = interactions.process_embeds(embed)
        payload["components"] = interactions.process_components(components)
        image = file.file.getvalue()
    elif saved and (mode == "Doublon" or len(games) > 1):
        # Une coupure après INSERT mais avant le rendu ne doit pas faire disparaître le récap.
        mode = next(saved[g].mode for g in reversed(games) if g in saved)
    else:
        return None, None
    if len(games) > 1 or not embed:
        wins = sum(str(row.victoire).lower() in ("true", "1", "t") for row in saved.values())
        modes = Counter(row.mode for row in saved.values())
        detail = " · ".join(f"{n} {q}" for q, n in sorted(modes.items()))
        count = len(saved)
        heading = "Rattrapage LoL" if len(games) > 1 else "Partie LoL enregistrée"
        payload["content"] = (
            f"**{heading} · {name}#{tag}**\n"
            f"{count}/{len(games)} en statistiques · {wins} V / {count - wins} D"
            + (f" · {detail}" if detail else "")
        )
    return {"mode": mode, "message": payload}, image


async def sync(engine, player, fetch_page, account, render, send):
    """Enregistrer tout le lot, préparer un seul message et avancer après confirmation."""
    async with reliability.tracking(engine, player.server_id, "lol", player.id_compte) as run:
        if not run:
            return
        batch = Batch(run, player)
        job = await asyncio.to_thread(batch.load)
        if job:
            games, processed, payload, image = job
        else:
            previous = str(player.id or 0).removeprefix("EUW1_")
            games = await reliability.missed_matches(fetch_page, f"EUW1_{previous}")
            if not games:
                return
            if any(not re.fullmatch(r"EUW1_[0-9]+", game) for game in games):
                raise Incident("riot", operation="identifiant de partie invalide")
            await asyncio.to_thread(batch.start, games)
            processed, payload, image = 0, None, None

        if not payload:
            await run.progress(len(games) - processed)
            me = await account()
            if not isinstance(me, dict) or me.get("puuid") != player.puuid or not me.get("gameName") or not me.get("tagLine"):
                raise Incident("riot", operation="compte absent ou incohérent")
            name, tag = me["gameName"].lower().replace(" ", ""), me["tagLine"].upper()
            saved = await asyncio.to_thread(batch.saved, games, name, tag)
            for index in range(processed, len(games)):
                game = games[index]
                latest = index == len(games) - 1
                rendered = ({}, "Doublon", None, None)
                if game not in saved:
                    rendered = await render(game, me, name, tag, latest)
                if latest:
                    saved = await asyncio.to_thread(batch.saved, games, name, tag)
                    payload, image = recap(games, saved, name, tag, rendered)
                else:
                    await asyncio.to_thread(batch.checkpoint, index + 1)
                    await run.progress(len(games) - index - 1)

        last = games[-1].removeprefix("EUW1_")
        if payload:
            # La première tentative et chaque reprise utilisent le même contenu et le même nonce.
            banned = await asyncio.to_thread(batch.checkpoint, len(games), payload, image)
            if not banned:
                await run.progress(0, pending=True)
                files = interactions.File(io.BytesIO(image), file_name="resume.png") if image else None
                sent = await send(
                    payload["mode"], files=files, allowed_mentions=interactions.AllowedMentions.none(),
                    **payload["message"], **reliability.delivery("lol", player.server_id, player.id_compte, last),
                )
                if not sent or not sent.id:
                    raise Incident("discord", operation="confirmation du récap absente")
        await asyncio.to_thread(batch.confirm, last)
        return last
