"""Journal public de ligue et boîte de réception privée."""

from sqlalchemy import text
from .database import transaction


def record(conn, season, actor, kind, body):
    return conn.execute(
        text("""INSERT INTO fantasy.journal (season_id,actor,kind,body)
                       VALUES (:season,:actor,:kind,:body) RETURNING id"""),
        dict(season=season, actor=actor, kind=kind, body=body),
    ).scalar_one()


def inbox(conn, season, key, body, user=None, *, expires=None):
    # Seules les offres encore valides ont aussi un MP à envoyer.
    conn.execute(
        text("""INSERT INTO fantasy.notice (season_id,event_key,channel_id,body,private_user,expires_at)
        VALUES (:s,:key,0,:body,:user,coalesce(:expires,now())) ON CONFLICT DO NOTHING"""),
        dict(s=season, key=key, body=body, user=user, expires=expires),
    )


def announce(conn, league, season, key, body, expires, private=None):
    conn.execute(
        text("""INSERT INTO fantasy.notice (season_id,event_key,channel_id,body,expires_at,private_user)
        VALUES (:s,:key,:channel,:body,:exp,:user) ON CONFLICT DO NOTHING"""),
        dict(
            s=season.id,
            key=key,
            channel=league.channel_id or 0,
            body=f"**Fantasy nº {league.id}** · {body}"[:1950],
            exp=expires,
            user=private,
        ),
    )


def history(*, guild_id, league_id, discord_user_id, kind, page=1):
    from .service import _league_row, member_id

    with transaction() as conn:
        league = _league_row(conn, league_id, guild_id)
        member_id(conn, league.id, discord_user_id)
        params = dict(league=league_id, user=discord_user_id, kind=kind, skip=(page - 1) * 4)
        if kind == "notifications":
            sql = """SELECT s.name,n.created_at,n.body FROM fantasy.notice n
                   JOIN fantasy.season s ON s.id=n.season_id
                   WHERE s.league_id=:league AND n.event_key NOT LIKE 'admin:%' AND (n.private_user IS NULL OR n.private_user=:user)
                   ORDER BY n.created_at DESC,n.event_key LIMIT 4 OFFSET :skip"""
        else:
            sql = """SELECT s.name,j.created_at,'<@'||j.actor||'> · '||j.body AS body
                   FROM fantasy.journal j JOIN fantasy.season s ON s.id=j.season_id
                   WHERE s.league_id=:league AND j.kind=:kind
                   ORDER BY j.id DESC LIMIT 4 OFFSET :skip"""
        rows = conn.execute(text(sql), params).all()
    lines = [f"**{league.name} · {kind.capitalize()}** · page {page}"]
    for row in rows:
        lines.append(f"\n<t:{int(row.created_at.timestamp())}:f> · {row.name[:35]}\n" + row.body[:375])
    return "\n".join(lines) if rows else "Aucun événement sur cette page."
