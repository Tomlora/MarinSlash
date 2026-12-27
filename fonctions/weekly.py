"""Bilan des comptes classés et des ligues publiques, du lundi 9 h au lundi 9 h à Paris."""
from collections import defaultdict
from datetime import timedelta
from io import BytesIO
from itertools import combinations
from statistics import mean
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw
from sqlalchemy import text

from fonctions.fantasy.cards import font, INK, PANEL, WHITE, MUTED, MINT, VIOLET
from fonctions.fantasy.locks import week_bounds

PARIS = ZoneInfo("Europe/Paris")


def period(now, weeks=1):
    end = week_bounds(now)[0]
    return week_bounds(end - timedelta(weeks=weeks - 1, hours=12))


def caption(window):
    start, end = (d.astimezone(PARIS) for d in window)
    return f"{start:%d/%m/%Y} – {end:%d/%m/%Y}  ·  9 h Paris"


def prepare(engine):
    with engine.begin() as conn:
        if conn.scalar(text("SELECT to_regclass('community_weekly')")):
            return
        conn.execute(text("SELECT pg_advisory_xact_lock(20270185)"))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS community_weekly (
                guild_id bigint PRIMARY KEY, channel_id bigint, enabled_at timestamptz NOT NULL,
                published_until timestamptz, retry_at timestamptz, message_id bigint
            )
        """))


def configure(engine, guild, channel):
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO community_weekly AS w (guild_id,channel_id,enabled_at)
            VALUES (:guild,:channel,now())
            ON CONFLICT (guild_id) DO UPDATE SET channel_id=excluded.channel_id,
               enabled_at=CASE WHEN w.channel_id IS NULL THEN now() ELSE w.enabled_at END,
               retry_at=NULL
        """), dict(guild=guild, channel=channel))


def claim(engine, end):
    """Réserver un envoi pendant 15 minutes. La confirmation seule clôture la semaine."""
    with engine.begin() as conn:
        return conn.execute(text("""
            WITH due AS (
                SELECT w.guild_id FROM community_weekly w JOIN channels_module m
                  ON m.server_id=w.guild_id AND m.activation
                WHERE w.channel_id IS NOT NULL AND w.enabled_at<=:due AND now()>=:due
                  AND (w.published_until IS NULL OR w.published_until<:end)
                  AND (w.retry_at IS NULL OR w.retry_at<=now())
                ORDER BY w.retry_at NULLS FIRST,w.guild_id LIMIT 1 FOR UPDATE OF w SKIP LOCKED
            )
            UPDATE community_weekly w SET retry_at=clock_timestamp()+interval '15 minutes'
            FROM due WHERE w.guild_id=due.guild_id
            RETURNING w.guild_id,w.channel_id,w.retry_at
        """), dict(end=end, due=end+timedelta(hours=1))).first()


def reserved(engine, job):
    with engine.connect() as conn:
        return conn.scalar(text("""
            SELECT true FROM community_weekly
            WHERE guild_id=:guild_id AND channel_id=:channel_id
              AND retry_at=:retry_at AND retry_at>now()
        """), job._asdict())


def complete(engine, job, end, message_id):
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE community_weekly SET published_until=:end,retry_at=NULL,message_id=:message
            WHERE guild_id=:guild_id AND channel_id=:channel_id AND retry_at=:retry_at
        """), dict(**job._asdict(), end=end, message=message_id))


def active(info):
    return [p for p in info.players if p.games or p.tft]


def best_duo(players):
    teams = defaultdict(list)
    for p in players:
        for g in p.games:
            teams[g.match_id, g.victoire].append(p.name)
    results = defaultdict(list)
    for (_, win), names in teams.items():
        for pair in combinations(sorted(names), 2):
            results[pair].append(win)
    eligible = [(pair, games) for pair, games in results.items() if len(games) >= 2 and any(games)]
    return max(eligible, key=lambda x: (sum(x[1]), sum(x[1])/len(x[1])), default=None)


def fantasy_leaders(info, start, label):
    groups = {name: (dict(scores), "") for name, scores in info.archived_scores}
    for board in info.boards:
        for week, duels in board.rounds:
            if week.starts_at != start or not week.games:
                continue
            scores = {user: score for pair in duels for user, score in pair}
            groups.setdefault(board.name, (scores, "" if week.closed else " · provisoire"))
    lines = []
    for league, (scores, status) in groups.items():
        if scores:
            high = max(scores.values())
            names = ", ".join(label(user) for user, value in scores.items() if value == high)
            lines.append((f"Fantasy · {league}", names, f"{high:.2f} pts{status}"))
    return lines


def highlights(info, start, label):
    rows = []
    players = active(info)
    lol = [p for p in players if p.games]
    if lol:
        mvp = max(lol, key=lambda p: (p.mvps, p.wins, -len(p.games)))
        if mvp.mvps:
            rows.append(("MVP de la semaine", mvp.name, f"{mvp.mvps} MVP en {len(mvp.games)} parties"))
        changes = [(info.change(p), p.name) for p in lol]
        gain = max((x for x in changes if x[0] is not None and x[0] > 0), default=None)
        loss = min((x for x in changes if x[0] is not None and x[0] < 0), default=None)
        if gain:
            rows.append(("Meilleure progression", gain[1], f"+{gain[0]} LP"))
        if loss:
            rows.append(("Plus forte baisse", loss[1], f"{loss[0]} LP"))
        streak = max(lol, key=lambda p: p.streak)
        if streak.streak > 1:
            rows.append(("Série de victoires", streak.name, f"{streak.streak} à la suite"))
        duo = best_duo(lol)
        if duo:
            pair, games = duo
            rows.append(("Duo de la semaine", " + ".join(pair), f"{sum(games)} V · {len(games)-sum(games)} D"))
        worst = max(((p, g) for p in lol for g in p.games if not g.victoire),
                    key=lambda x: x[1].deaths, default=None)
        if worst:
            p, game = worst
            rows.append(("Défaite avec le plus de morts", p.name,
                         f"{game.champion} · {game.kills}/{game.deaths}/{game.assists}"))
        records = sum(p.records for p in lol)
        if records:
            leader = max(lol, key=lambda p: p.records)
            rows.append(("Records battus", f"{records} au total", f"{leader.name} · {leader.records}"))
    tft = [p for p in players if len(p.tft) >= 3]
    if tft:
        best = min(tft, key=lambda p: (mean(p.positions), -len(p.tft)))
        rows.append(("TFT · meilleur placement moyen", best.name,
                     f"{mean(best.positions):.2f} sur {len(best.tft)} parties"))
    rows.extend(fantasy_leaders(info, start, label))
    return rows


def totals(info):
    lol = {g.match_id for p in info.players for g in p.games}
    tft = {g.match_id for p in info.players for g in p.tft}
    return f"{len(active(info))} comptes   /   {len(lol)} parties Solo/Duo   /   {len(tft)} parties TFT classées"


def card(window, summary, rows):
    """Carte en mémoire. La version texte reste disponible sans pièces jointes."""
    shown = rows[:10]
    height = 266 + 156 * ((len(shown) + 1) // 2)
    image = Image.new("RGB", (1180, height), INK)
    pen = ImageDraw.Draw(image)

    def label(x, y, value, size, color, width, bold=True):
        face = font(size, bold)
        s = " ".join(str(value).split())
        if pen.textlength(s, font=face) > width:
            while s and pen.textlength(s + "…", font=face) > width:
                s = s[:-1]
            s += "…"
        pen.text((x, y), s, color, face, anchor="lm")

    pen.rounded_rectangle((40, 35, 54, 117), radius=7, fill=MINT)
    label(76, 47, "MARIN    /    COMMUNAUTÉ", 19, MINT, 480)
    label(74, 97, "La semaine du serveur", 45, WHITE, 680)
    label(746, 98, caption(window), 20, MUTED, 411, False)
    label(44, 161, summary, 23, WHITE, 1090, False)
    for i, (title, who, stat) in enumerate(shown):
        x, y = 40 + 560 * (i % 2), 201 + 156 * (i // 2)
        pen.rounded_rectangle((x, y, x + 540, y + 139), radius=19, fill=PANEL)
        color = MINT if i % 2 == 0 else VIOLET
        label(x+24, y+31, title.upper(), 16, color, 488)
        label(x+24, y+73, who, 28, WHITE, 488)
        label(x+24, y+110, stat, 20, MUTED, 488, False)
    label(42, height-36, "LOL   /   TFT   /   FANTASY", 16, MINT, 430)
    label(789, height-36, "BILAN HEBDOMADAIRE", 16, MUTED, 350)
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
