"""Reprise des suivis, quotas Riot et identifiants stables de livraison Discord."""
import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
import hashlib
import logging
import threading
import time
from uuid import uuid4

import aiohttp
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

log = logging.getLogger(__name__)


class Incident(RuntimeError):
    """Code exploitable par la supervision sans URL, jeton ou contenu Discord."""


def retry_delay(attempts):
    return timedelta(minutes=min(60, 2 ** max(1, min(attempts, 6))))


def delivery(*identity):
    """Même nonce pour le même message logique, y compris après un redémarrage."""
    raw = "\0".join(str(v) for v in identity).encode()
    return dict(nonce=hashlib.sha256(raw).hexdigest()[:24], enforce_nonce=True)


def error_code(exc, pending=False):
    if isinstance(exc, Incident):
        return str(exc)
    if isinstance(exc, SQLAlchemyError):
        return "db"
    if isinstance(exc, aiohttp.ClientResponseError):
        if exc.status in (401, 403):
            return "key"
        return "rate" if exc.status == 429 else "riot"
    if getattr(exc, "status", None) in (403, 404) or type(exc).__name__ in ("Forbidden", "NotFound"):
        return "permission"
    if pending:
        return "discord"
    return "riot" if isinstance(exc, (aiohttp.ClientError, TimeoutError, asyncio.TimeoutError)) else "other"


# Les récapitulatifs et le bot utilisent deux boucles asyncio dans des threads différents.
# Le verrou ne protège que le calcul d'un créneau, jamais une opération réseau.
_quota_lock = threading.Lock()
_next = {}
_paused = {}
_interval = {}


async def limit(key):
    while True:
        with _quota_lock:
            now = time.monotonic()
            delay = max(_paused.get(key, 0), _next.get(key, 0)) - now
            if delay <= 0:
                _next[key] = now + _interval.get(key, 0.1)
                return
        await asyncio.sleep(delay)


def cooldown(key, headers):
    try:
        seconds = max(1, int(headers.get("Retry-After", 1)))
    except (TypeError, ValueError):
        seconds = 1
    with _quota_lock:
        _paused[key] = max(_paused.get(key, 0), time.monotonic() + seconds)


def quotas(key, headers):
    """Espacer les requêtes selon la fenêtre applicative Riot la plus contraignante."""
    try:
        windows = [tuple(map(int, item.split(":"))) for item in headers["X-App-Rate-Limit"].split(",")]
        spacing = max(seconds / count for count, seconds in windows if count > 0 and seconds > 0)
    except (KeyError, AttributeError, TypeError, ValueError):
        return
    with _quota_lock:
        _interval[key] = spacing
        _next[key] = max(_next.get(key, 0), time.monotonic() + spacing)


def riot_trace(key):
    """Partager la cadence des requêtes Riot entre le suivi et les workers de rendu."""
    trace = aiohttp.TraceConfig()

    async def start(session, context, request):
        if (request.url.host or "").endswith(".api.riotgames.com"):
            await limit(key)

    async def end(session, context, request):
        if (request.url.host or "").endswith(".api.riotgames.com"):
            response = request.response
            quotas(key, response.headers)
            if response.status == 429:
                cooldown(key, response.headers)
            if response.status in (401, 403, 429) or (
                response.status >= 400 and "/match/v5/" in request.url.path
            ):
                response.release()
                raise Incident({401: "key", 403: "key", 429: "rate"}.get(response.status, "riot"))

    trace.on_request_start.append(start)
    trace.on_request_end.append(end)
    return trace


async def missed_matches(fetch, last, size=20):
    """Historique antéchronologique Riot → nouveaux identifiants dans l'ordre de jeu."""
    seen, missed = set(), []
    start = 0
    while True:
        page = await fetch(start, size)
        if not isinstance(page, list) or not all(isinstance(m, str) and m for m in page):
            raise Incident("riot")
        before = len(seen)
        for match in page:
            if match == last:
                return missed[::-1]
            if match not in seen:
                seen.add(match)
                missed.append(match)
        if len(page) < size:
            return missed[::-1]
        if len(seen) == before:
            # Une réponse répétée ne justifie jamais d'avancer le curseur.
            raise Incident("riot")
        start += len(page)


def ensure_schema(engine):
    with engine.begin() as conn:
        if conn.scalar(text("SELECT to_regclass('marin_sync')")):
            return
        conn.execute(text("SELECT pg_advisory_xact_lock(20270182)"))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS marin_sync (
                guild_id bigint NOT NULL, source text NOT NULL, account_id bigint NOT NULL,
                checked_at timestamptz NOT NULL, success_at timestamptz, error text,
                failing_since timestamptz, backlog integer NOT NULL DEFAULT 0,
                pending_since timestamptz, retry_at timestamptz, attempts integer NOT NULL DEFAULT 0,
                lease_until timestamptz, token text,
                PRIMARY KEY(guild_id,source,account_id)
            )
        """))


_KEY = "guild_id=:guild AND source=:source AND account_id=:account AND token=:token"


class Tracking:
    def __init__(self, engine, guild, source, account):
        self.engine = engine
        self.params = dict(guild=int(guild), source=source, account=int(account), token=uuid4().hex)
        self.pending = False

    def claim(self):
        ensure_schema(self.engine)
        with self.engine.begin() as conn:
            return conn.scalar(text("""
                INSERT INTO marin_sync AS s(guild_id,source,account_id,checked_at,lease_until,token)
                VALUES(:guild,:source,:account,now(),now()+interval '10 minutes',:token)
                ON CONFLICT(guild_id,source,account_id) DO UPDATE SET
                    checked_at=now(), lease_until=EXCLUDED.lease_until, token=EXCLUDED.token
                WHERE (s.lease_until IS NULL OR s.lease_until<=now())
                  AND (s.retry_at IS NULL OR s.retry_at<=now())
                RETURNING true
            """), self.params)

    def update(self, backlog, pending):
        with self.engine.begin() as conn:
            updated = conn.execute(text(f"""
                UPDATE marin_sync SET backlog=:backlog,checked_at=now(),
                    pending_since=CASE WHEN :pending THEN coalesce(pending_since,now()) END,
                    lease_until=now()+interval '10 minutes' WHERE {_KEY}
            """), dict(self.params, backlog=backlog, pending=pending))
            if updated.rowcount != 1:
                raise Incident("other")
        self.pending = pending

    async def progress(self, backlog, pending=False):
        await asyncio.to_thread(self.update, backlog, pending)

    def finish(self, error):
        with self.engine.begin() as conn:
            if not error:
                conn.execute(text(f"""
                    UPDATE marin_sync SET success_at=now(),checked_at=now(),error=NULL,failing_since=NULL,
                        pending_since=NULL,backlog=0,retry_at=NULL,attempts=0,lease_until=NULL,token=NULL
                    WHERE {_KEY}
                """), self.params)
            else:
                conn.execute(text(f"""
                    UPDATE marin_sync SET error=:error,checked_at=now(),failing_since=coalesce(failing_since,now()),
                        attempts=attempts+1,retry_at=now()+interval '1 minute'*least(60,power(2,least(attempts+1,6))),
                        lease_until=NULL,token=NULL WHERE {_KEY}
                """), dict(self.params, error=error))


@asynccontextmanager
async def tracking(engine, guild, source, account):
    run = Tracking(engine, guild, source, account)
    if not await asyncio.to_thread(run.claim):
        yield None
        return
    try:
        yield run
    except Exception as exc:
        try:
            await asyncio.to_thread(run.finish, error_code(exc, run.pending))
        except SQLAlchemyError:
            log.exception("Échec du suivi de l’incident %s", source)
        raise
    else:
        await asyncio.to_thread(run.finish, None)
