"""Gestion d'une ligue. Le manager désigne une place, conservée lors d'un remplacement."""

from __future__ import annotations

from secrets import token_urlsafe
from .journal import record
from .service import invite_hash
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .database import transaction
from .draft import manager_for_pick
from .service import (
    FantasyServiceError,
    _current_season_row,
    _league_row,
    _manager_rows,
    _clean_name,
    _announce_turn,
    draft_destination,
)


def _remind(conn, league, season, reason, only=None):
    if league.status != "draft":
        return
    row = conn.execute(
        text("""
        SELECT count(p.id)+1 AS number FROM fantasy.draft d
        LEFT JOIN fantasy.draft_pick p ON p.draft_id=d.id
        WHERE d.season_id=:season AND d.status='active' AND NOT d.paused
        GROUP BY d.id
    """),
        dict(season=season.id),
    ).first()
    if row:
        ordered = sorted(_manager_rows(conn, league.id), key=lambda m: m.draft_position)
        users = {m.id: m.discord_user_id for m in ordered}
        target = users[manager_for_pick(list(users), row.number)]
        if only is None or only == target:
            _announce_turn(
                conn, season.id, target, row.number, reason,
                destination=draft_destination(league.draft_platform, league.id),
            )


def owner(conn, league_id, guild_id, user):
    league = _league_row(conn, league_id, guild_id, for_update=True)
    if user != league.owner_discord_id:
        raise FantasyServiceError("Action réservée au propriétaire de cette Fantasy.")
    return league


def manage(
    *, league_id, guild_id, discord_user_id, action, target=None, replacement=None, channel=None, name=None
):
    with transaction() as conn:
        if action == "quitter":
            league = _league_row(conn, league_id, guild_id, for_update=True)
            target = discord_user_id
        else:
            league = owner(conn, league_id, guild_id, discord_user_id)
        members = {r.discord_user_id: r.id for r in _manager_rows(conn, league_id)}
        season = _current_season_row(conn, league_id)
        args = dict(
            league=league_id,
            season=season.id,
            target=target,
            manager=members.get(target),
            replacement=replacement,
            channel=channel,
        )
        if league.status == "cancelled":
            raise FantasyServiceError("Cette ligue a été annulée.")
        if action == "supprimer":
            if league.status == "finished":
                raise FantasyServiceError("Cette saison est déjà archivée.")
            conn.execute(
                text("""UPDATE fantasy.league SET status='cancelled',draft_at=NULL,channel_id=NULL
                                WHERE id=:league"""),
                args,
            )
            conn.execute(
                text(
                    "UPDATE fantasy.draft SET status='cancelled',pick_deadline=NULL WHERE season_id=:season AND status='active'"
                ),
                args,
            )
            conn.execute(
                text(
                    "UPDATE fantasy.trade SET status='invalidated',resolved_at=now() WHERE season_id=:season AND status='pending'"
                ),
                args,
            )
            record(conn, season.id, discord_user_id, "managers", "Ligue annulée")
            return "Ligue annulée. Les inscriptions et les opérations sont fermées. Historique conservé."
        if action in ("prive", "public"):
            code = token_urlsafe(12) if action == "prive" else None
            conn.execute(
                text(
                    "UPDATE fantasy.league SET channel_id=CASE WHEN invite_digest IS NULL AND CAST(:digest AS text) IS NOT NULL THEN NULL ELSE channel_id END,invite_digest=:digest WHERE id=:league"
                ),
                dict(args, digest=invite_hash(code)),
            )
            return (
                f"Nouveau code privé · `{code}`. Vérifie le salon d’annonces avec /fantasy gestion salon."
                if code
                else "Accès public sur ce serveur."
            )
        if action == "reintegrer":
            result = conn.execute(
                text("""UPDATE fantasy.manager SET excluded=false WHERE league_id=:league
                AND discord_user_id=:target AND excluded"""),
                args,
            )
            if not result.rowcount:
                raise FantasyServiceError("Ce membre n’est pas exclu.")
            record(conn, season.id, discord_user_id, "managers", f"Exclusion levée pour <@{target}>")
            return "Exclusion levée. Le membre peut se réinscrire."
        if action == "salon":
            conn.execute(
                text("""UPDATE fantasy.league SET channel_id=:channel,
                           announcements_enabled=:enabled WHERE id=:league"""),
                dict(args, enabled=bool(channel)),
            )
            conn.execute(
                text(
                    "UPDATE fantasy.notice SET channel_id=0 WHERE season_id=:season AND delivered_at IS NULL"
                ),
                args,
            )
            if channel:
                _remind(conn, league, season, "Draft en cours")
            return f"Annonces dans <#{channel}>." if channel else "Annonces désactivées."
        if action in {"quitter", "exclure", "remplacer", "transferer"}:
            if target not in members:
                raise FantasyServiceError("Sélectionne un manager de cette ligue.")
            if target == league.owner_discord_id:
                raise FantasyServiceError("Transfère d’abord la propriété à un autre manager.")
            if action == "transferer":
                conn.execute(
                    text("UPDATE fantasy.league SET owner_discord_id=:target WHERE id=:league"), args
                )
                record(conn, season.id, discord_user_id, "managers", f"Propriété transférée à <@{target}>")
                return f"<@{target}> dirige désormais cette ligue."
            if action != "remplacer":
                if league.status != "registration":
                    raise FantasyServiceError(
                        "Après les inscriptions, remplace le manager pour garder sa place."
                    )
                conn.execute(
                    text("UPDATE fantasy.manager SET enrolled=false,excluded=:ban WHERE id=:manager"),
                    dict(args, ban=action == "exclure"),
                )
                conn.execute(text("DELETE FROM fantasy.preference WHERE manager_id=:manager"), args)
                record(
                    conn,
                    season.id,
                    discord_user_id,
                    "managers",
                    f"Exclusion de <@{target}>" if action == "exclure" else "Départ",
                )
                return "Exclusion enregistrée." if action == "exclure" else "Inscription retirée."
            if not replacement or replacement in members or league.status == "finished":
                raise FantasyServiceError(
                    "Choisis un membre extérieur à la ligue pendant une saison en cours."
                )
            if conn.execute(
                text("""
                SELECT 1 FROM fantasy.manager WHERE league_id=:league AND discord_user_id=:replacement
            """),
                args,
            ).first():
                raise FantasyServiceError(
                    "Ce membre a déjà une place historique. Réinscris-le entre deux splits."
                )
            conn.execute(
                text("UPDATE fantasy.manager SET discord_user_id=:replacement WHERE id=:manager"), args
            )
            conn.execute(
                text("""
                UPDATE fantasy.trade SET status='invalidated',resolved_at=now() WHERE season_id=:season
                AND status='pending' AND :manager IN (proposer_manager_id,recipient_manager_id)
            """),
                args,
            )
            conn.execute(text("DELETE FROM fantasy.preference WHERE manager_id=:manager"), args)
            conn.execute(text("DELETE FROM fantasy.lineup_plan WHERE manager_id=:manager"), args)
            record(
                conn,
                season.id,
                discord_user_id,
                "managers",
                f"<@{replacement}> reprend la place de <@{target}>",
            )
            _remind(conn, league, season, "Changement de manager", only=replacement)
            return f"<@{replacement}> reprend la place et les points de <@{target}>."
        if action == "split":
            if league.status != "finished":
                raise FantasyServiceError("Clôture la saison avant de rouvrir les inscriptions.")
            try:
                conn.execute(
                    text("INSERT INTO fantasy.season (league_id,name) VALUES (:league,:name)"),
                    dict(args, name=_clean_name(name, "Le nom du split")),
                )
            except IntegrityError as exc:
                raise FantasyServiceError("Nom de saison déjà utilisé.") from exc
            conn.execute(text("UPDATE fantasy.manager SET draft_position=NULL WHERE league_id=:league"), args)
            conn.execute(
                text("""UPDATE fantasy.league SET status='registration',draft_platform='discord',
                        draft_seconds=120 WHERE id=:league"""), args,
            )
            return "Nouveau split ouvert. Les managers restent inscrits, les choix repartent à zéro."
        if league.status != "draft" or action not in {"pause", "reprendre", "annuler"}:
            raise FantasyServiceError("Aucun draft en cours pour cette action.")
        conn.execute(
            text("""
            DELETE FROM fantasy.notice WHERE season_id=:season AND event_key LIKE 'pick:%'
              AND delivered_at IS NULL
        """),
            args,
        )
        if action == "annuler":
            conn.execute(text("DELETE FROM fantasy.draft WHERE season_id=:season AND status='active'"), args)
            conn.execute(text("UPDATE fantasy.manager SET draft_position=NULL WHERE league_id=:league"), args)
            conn.execute(
                text("""UPDATE fantasy.league SET status='registration',draft_platform='discord',
                        draft_seconds=120 WHERE id=:league"""), args,
            )
            return "Draft annulé et choix retirés. Les inscriptions sont rouvertes."
        paused = action == "pause"
        changed = conn.execute(
            text("""
            UPDATE fantasy.draft SET paused=:paused, pick_deadline=CASE WHEN :paused THEN NULL
                ELSE clock_timestamp()+make_interval(secs=>pick_seconds) END
            WHERE season_id=:season AND status='active' AND (paused<>:paused OR (NOT :paused AND pick_deadline IS NULL))
        """),
            dict(args, paused=paused),
        )
        if not changed.rowcount:
            raise FantasyServiceError("Le draft est déjà dans cet état.")
        if not paused:
            _remind(conn, league, season, "Reprise du draft")
        return "Draft en pause." if paused else "Draft relancé avec le délai complet pour ce tour."


def recover(*, guild_id, league_id, old_owner, successor, admin):
    """L'appelant vérifie l'absence sur Discord avant la prise du verrou."""
    with transaction() as conn:
        league = owner(conn, league_id, guild_id, old_owner)
        if (
            league.status == "cancelled"
            or successor == old_owner
            or successor not in {r.discord_user_id for r in _manager_rows(conn, league_id)}
        ):
            raise FantasyServiceError("Désigne un autre manager inscrit et présent sur le serveur.")
        conn.execute(
            text("UPDATE fantasy.league SET owner_discord_id=:u WHERE id=:id"),
            dict(u=successor, id=league_id),
        )
        record(
            conn,
            _current_season_row(conn, league_id).id,
            admin,
            "managers",
            f"Reprise administrative · <@{old_owner}> → <@{successor}>",
        )
        return f"Propriété transférée à <@{successor}>. Sa place et les scores sont conservés."
