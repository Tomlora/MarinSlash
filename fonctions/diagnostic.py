"""Supervision par serveur à partir des passages réels des tâches du bot."""
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.engine import Row

from fonctions import reliability


def prepare(engine):
    reliability.ensure_schema(engine)
    with engine.begin() as conn:
        if conn.scalar(text("SELECT to_regclass('marin_monitor')")):
            return
        conn.execute(text("SELECT pg_advisory_xact_lock(2027018207)"))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS marin_monitor (
                guild_id bigint PRIMARY KEY, channel_id bigint NOT NULL,
                enabled_at timestamptz NOT NULL DEFAULT clock_timestamp(),
                reported text[] NOT NULL DEFAULT '{}', revision bigint NOT NULL DEFAULT 0,
                retry_at timestamptz
            )
        """))


def configure(engine, guild, channel):
    with engine.begin() as conn:
        if not channel:
            conn.execute(text("DELETE FROM marin_monitor WHERE guild_id=:guild"), dict(guild=guild))
            return
        conn.execute(text("""
            INSERT INTO marin_monitor AS m (guild_id,channel_id) VALUES (:guild,:channel)
            ON CONFLICT (guild_id) DO UPDATE SET channel_id=excluded.channel_id,
                enabled_at=excluded.enabled_at, reported='{}', revision=0, retry_at=NULL
            WHERE m.channel_id<>excluded.channel_id
        """), dict(guild=guild, channel=channel))


def monitored(engine):
    with engine.connect() as conn:
        return conn.scalars(text("""
            SELECT guild_id FROM marin_monitor
            WHERE retry_at IS NULL OR retry_at<=now() ORDER BY guild_id
        """)).all()


def reserve(engine, monitor):
    """Réserver la transition lue, même si plusieurs instances surveillent le serveur."""
    with engine.begin() as conn:
        return conn.scalar(text("""
            UPDATE marin_monitor SET retry_at=clock_timestamp()+interval '5 minutes'
            WHERE guild_id=:guild_id AND channel_id=:channel_id AND enabled_at=:enabled_at
              AND revision=:revision AND (retry_at IS NULL OR retry_at<=now())
            RETURNING retry_at
        """), monitor._asdict())


def acknowledge(engine, monitor, lease, issues):
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE marin_monitor SET reported=:issues,revision=revision+1,
                retry_at=clock_timestamp()+interval '15 minutes'
            WHERE guild_id=:guild_id AND channel_id=:channel_id AND enabled_at=:enabled_at
              AND revision=:revision AND retry_at=:lease
        """), dict(monitor._asdict(), lease=lease, issues=sorted(issues)))


def stamp(at):
    return f"<t:{int(at.timestamp())}:R>" if at else "jamais"


@dataclass
class Report:
    now: datetime
    monitor: Row | None = None
    lines: list[str] = field(default_factory=list)
    issues: set[str] = field(default_factory=set)
    channels: list[tuple[str, int | None]] = field(default_factory=list)
    modules: set[str] = field(default_factory=set)

    def silent(self, checked, minutes):
        # Avant le premier passage, laisser à la tâche le temps de démarrer.
        since = checked or (self.monitor and self.monitor.enabled_at)
        return bool(since and self.now - since > timedelta(minutes=minutes))

    def message(self):
        parts = ["**Diagnostic du serveur**", *self.lines]
        if self.issues:
            parts.extend(["**À vérifier**", *sorted(self.issues)])
        else:
            parts.append("Aucun seuil d’alerte atteint.")
        parts.append(f"Alertes dans <#{self.monitor.channel_id}>" if self.monitor else "Alertes désactivées.")
        return "\n".join(parts)[:1990]

    def transition(self):
        previous = set(self.monitor.reported)
        if previous == self.issues:
            return None
        parts = []
        if self.issues:
            parts.extend(["**⚠️ Incidents en cours**", *sorted(self.issues)])
        if resolved := previous - self.issues:
            parts.extend(["**✅ Incidents résolus**", *sorted(resolved)])
        return "\n".join(parts)[:1900] + "\nDétails avec `/diagnostic`."


def _game(report, label, key, rows, pending_accounts, remaining):
    def pending(row):
        return row.pending_since is not None or row.id_compte in pending_accounts

    report.modules.add(label)
    checked = max((r.checked_at for r in rows if r.checked_at), default=None)
    success = max((r.success_at for r in rows if r.success_at), default=None)
    backlog = sum(remaining.get(r.id_compte, r.backlog or 0) for r in rows)
    failed = sum(bool(r.error) for r in rows)
    waiting = sum(pending(r) for r in rows)
    broken = sum(pending(r) and bool(r.error) for r in rows)
    report.lines.append(
        f"**{label}** · comptes suivis {len(rows)} dont {failed} en échec · contrôle {stamp(checked)} · succès {stamp(success)}"
        f"\nRécaps en attente {waiting} dont {broken} en erreur · parties à récupérer {backlog}"
    )
    if limited := [r for r in rows if r.error == "rate"]:
        retry = min((r.retry_at for r in limited if r.retry_at), default=None)
        resume = f"reprise possible {stamp(retry)}" if retry and retry > report.now else "reprise au prochain passage"
        report.lines.append(f"Quota Riot (HTTP 429) · {len(limited)} compte{'s' if len(limited) > 1 else ''} · {resume}")
    has_key = bool(os.getenv(key, "").strip())
    if not has_key:
        report.issues.add(f"{label} · clé Riot absente")
    if report.silent(checked, 20) and any(not r.retry_at or r.retry_at <= report.now for r in rows):
        report.issues.add(f"{label} · aucun contrôle depuis 20 min")
    if backlog >= 20:
        report.issues.add(f"{label} · au moins 20 parties à récupérer")
    for row in rows:
        if row.error and (has_key or row.error != "key"):
            reason = reliability.ERRORS.get(row.error, "synchronisation en échec")
            if row.error in ("key", "permission") or report.silent(row.failing_since, 15):
                report.issues.add(f"{label} · {reason}")
        if pending(row) and report.silent(row.pending_since, 15):
            report.issues.add(f"{label} · récap bloqué depuis 15 min")


def _games(conn, report, guild):
    settings = conn.execute(text("""
        SELECT m.league_ranked, m.league_tft, c.chan_tracklol, c.chan_lol_others, c.chan_tft
        FROM channels_module m LEFT JOIN channels_discord c ON c.server_id=m.server_id
        WHERE m.server_id=:guild AND m.activation
    """), dict(guild=guild)).first()
    if not settings or not settings.league_ranked:
        report.lines.append("LoL et TFT · suivi désactivé")
        return
    for source, label, key in (("lol", "LoL", "API_LOL"), ("tft", "TFT", "API_tft")):
        if source == "tft" and not settings.league_tft:
            report.lines.append("TFT · suivi désactivé")
            continue
        rows = conn.execute(text("""
            SELECT t.id_compte, s.checked_at, s.success_at, s.error, s.failing_since,
                   s.pending_since, s.retry_at, s.backlog
            FROM tracker t LEFT JOIN marin_sync s ON s.guild_id=t.server_id
              AND s.source=:source AND s.account_id=t.id_compte
            WHERE t.server_id=:guild AND t.activation AND NOT coalesce(t.banned,false)
        """), dict(guild=guild, source=source)).all()
        if not rows:
            report.lines.append(f"{label} · aucun compte actif")
            continue
        pending, remaining = set(), {}
        if source == "lol":
            report.channels.extend([("LoL classé", settings.chan_tracklol), ("LoL autres", settings.chan_lol_others)])
            # La file peut avoir été écrite juste avant un arrêt, sans mise à jour de marin_sync.
            if conn.scalar(text("SELECT to_regclass('marin_lol_outbox')")):
                for batch in conn.execute(text("""
                    SELECT o.account_id, cardinality(o.games)-o.processed AS remaining, o.payload IS NOT NULL AS ready
                    FROM marin_lol_outbox o JOIN tracker t ON t.id_compte=o.account_id AND t.server_id=o.guild_id
                    WHERE o.guild_id=:guild AND t.puuid=o.puuid AND coalesce(t.id::text,'0')=o.previous_id
                """), dict(guild=guild)):
                    remaining[batch.account_id] = batch.remaining
                    if batch.ready:
                        pending.add(batch.account_id)
        else:
            report.channels.append(("TFT", settings.chan_tft))
            if conn.scalar(text("""SELECT count(*)=2 FROM pg_attribute
                WHERE attrelid=to_regclass('trackertft') AND attname IN ('tracker_id','pending_recap')
            """)):
                pending = set(conn.scalars(text("""
                    SELECT tracker_id FROM trackertft f JOIN tracker t ON f.tracker_id=t.id_compte
                    WHERE t.server_id=:guild AND f.pending_recap IS NOT NULL
                """), dict(guild=guild)))
        _game(report, label, key, rows, pending, remaining)


def _fantasy(conn, report, guild):
    if not conn.scalar(text("SELECT to_regclass('fantasy.league')")):
        report.lines.append("Fantasy · non installé")
        return
    # L’installation minimale précède la migration qui ajoute le salon de la ligue.
    active = conn.scalars(text("""
        SELECT DISTINCT CAST(to_jsonb(l)->>'channel_id' AS bigint) FROM fantasy.league l
        WHERE l.guild_id=:guild AND l.status IN ('registration','draft','active')
    """), dict(guild=guild)).all()
    if active:
        report.modules.add("Fantasy")
    report.channels.extend(("Fantasy", channel) for channel in active if channel)
    if active and conn.scalar(text("""SELECT EXISTS (SELECT FROM pg_attribute
            WHERE attrelid=to_regclass('fantasy.sync_job') AND attname='failing_since')
    """)):
        jobs = {j.kind: j for j in conn.execute(text("""
            SELECT kind, last_attempt_at, last_success_at, failing_since,
                   last_error IS NOT NULL AS failed
            FROM fantasy.sync_job WHERE source='leaguepedia-2027'
        """))}
        report.lines.append("**Leaguepedia / Fantasy** · derniers imports réussis")
        for kind, name, delay in (("schedule", "Calendrier", 120), ("results", "Résultats", 120),
                                  ("pool", "Effectifs", 1440)):
            job = jobs.get(kind)
            failed = job and job.failed
            report.lines.append(f"{name} · {stamp(job and job.last_success_at)}" + (" · en erreur" if failed else ""))
            if report.silent(job and job.last_attempt_at, delay):
                report.issues.add(f"Fantasy · {name.lower()} sans contrôle depuis {delay // 60} h")
            elif failed and report.silent(job.failing_since, 120):
                report.issues.add(f"Leaguepedia · {name.lower()} en erreur depuis 2 h")
        if conn.scalar(text("SELECT to_regclass('fantasy.schedule_coverage')")) and conn.scalar(text("""
            SELECT EXISTS (SELECT FROM fantasy.schedule_coverage
                WHERE source<>'Leaguepedia' AND refreshed_at>now()-interval '2 hours')
        """)):
            report.lines.append("Calendrier de secours utilisé.")
    elif active:
        report.issues.add("Fantasy · suivi des imports indisponible")
    else:
        report.lines.append("Leaguepedia · aucune ligue active")
    if conn.scalar(text("""SELECT EXISTS (SELECT FROM pg_attribute
            WHERE attrelid=to_regclass('fantasy.notice') AND attname='last_error')
    """)):
        from fonctions.fantasy.events import NOTICE_PENDING

        notices = conn.execute(text(f"""
            SELECT count(*) AS waiting, count(n.last_error) AS broken, min(n.created_at) AS oldest,
                   bool_or(n.last_error IN ('forbidden','unavailable')) AS denied
            {NOTICE_PENDING} AND l.guild_id=:guild AND (n.channel_id<>0 OR n.private_user IS NOT NULL)
        """), dict(guild=guild)).one()
        report.lines.append(f"Notifications Fantasy en attente {notices.waiting} dont {notices.broken} en erreur")
        if notices.waiting:
            report.modules.add("Fantasy")
        if notices.denied:
            report.issues.add("Fantasy · destination inaccessible")
        if notices.waiting and report.silent(notices.oldest, 15):
            report.issues.add("Fantasy · notification bloquée depuis 15 min")


def read(engine, guild):
    with engine.connect() as conn:
        start = perf_counter()
        now = conn.scalar(text("SELECT clock_timestamp()"))
        elapsed = (perf_counter() - start) * 1000
        monitor = conn.execute(text("SELECT * FROM marin_monitor WHERE guild_id=:guild"), dict(guild=guild)).first()
        report = Report(now, monitor)
        report.lines.append(f"PostgreSQL · OK ({elapsed:.0f} ms)")
        _games(conn, report, guild)
        _fantasy(conn, report, guild)
        if conn.scalar(text("SELECT to_regclass('community_weekly')")):
            weekly = conn.scalar(text("""
                SELECT w.channel_id FROM community_weekly w JOIN channels_module m
                    ON m.server_id=w.guild_id AND m.activation WHERE w.guild_id=:guild
            """), dict(guild=guild))
            if weekly:
                report.channels.append(("Bilan hebdo", weekly))
                report.modules.add("Bilan hebdo")
        if monitor:
            report.channels.append(("Alertes", monitor.channel_id))
        return report
