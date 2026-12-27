"""Données des commandes communautaires. Toutes les lectures sont limitées au serveur."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import groupby
import logging
from statistics import mean

from sqlalchemy import text

from fonctions.fantasy.service import FantasyServiceError, _current_season_row, check_view
from fonctions.fantasy.standings import _build, tie_break
from fonctions.lol_lp import rank_change, unranked

log = logging.getLogger(__name__)


class CommunityError(ValueError):
    """Message présentable au membre Discord."""


@dataclass
class Player:
    id: int
    owner: int
    name: str
    lol_rank: str = "Non classé"
    tft_rank: str = "En attente"
    games: list = field(default_factory=list)
    tft: list = field(default_factory=list)

    @property
    def wins(self):
        return sum(g.victoire for g in self.games)

    @property
    def mvps(self):
        return sum(g.mvp == 1 for g in self.games)

    @property
    def records(self):
        return sum(g.records for g in self.games)

    @property
    def streak(self):
        return max((len(list(group)) for won, group in groupby(self.games, lambda g: g.victoire) if won),
                   default=0)

    @property
    def positions(self):
        return [g.top for g in self.tft]

    @property
    def best_role(self):
        roles = Counter(g.role for g in self.games if g.role)
        return roles.most_common(1)[0][0] if roles else "—"


@dataclass
class Snapshot:
    players: list
    season: int
    set_number: int
    ranks: dict
    boards: list
    end: datetime
    archived_scores: list = field(default_factory=list)

    def change(self, player, days=None):
        """Écart réel entre rangs. Ne pas additionner les LP lors d'une promotion."""
        games = player.games
        if days:
            games = [g for g in games if g.played >= self.end - timedelta(days=days)]
        if not games:
            return None
        first, last = games[0], games[-1]
        if first.season != last.season or first.previous_season != last.season:
            return None
        if first.previous_rank not in self.ranks or last.ranking not in self.ranks:
            return None
        if first.previous_lp is None or last.lp is None:
            return None
        return rank_change(first.previous_rank, first.previous_lp, last.ranking, last.lp, self.ranks).lp


def rank_label(tier, rank, lp):
    if not tier or unranked(f"{tier} {rank or ''}"):
        return "Non classé"
    return f"{tier.title()} {rank} · {int(lp or 0)} LP"


def accounts(conn, guild):
    return conn.execute(text("""
        SELECT t.id_compte AS id, t.discord AS owner, t.riot_id || '#' || t.riot_tagline AS name,
               m.league_tft AS tft_enabled
        FROM tracker t JOIN channels_module m USING (server_id)
        WHERE t.server_id=:guild AND t.activation AND NOT coalesce(t.banned,false)
          AND m.activation AND m.league_ranked
        ORDER BY t.riot_id,t.riot_tagline,t.id_compte
    """), {"guild": guild}).all()


def suggestions(engine, guild, query):
    with engine.connect() as conn:
        return [a.name for a in accounts(conn, guild)
                if query.replace(" ", "").casefold() in a.name.casefold()][:25]


def select_account(rows, target, owner):
    if target is None:
        candidates = [r for r in rows if str(r.owner) == str(owner)]
    elif isinstance(target, int):
        candidates = [r for r in rows if r.id == target]
    else:
        key = target.replace(" ", "").casefold()
        candidates = [r for r in rows if key in (r.name.casefold(), r.name.split("#")[0].casefold())]
    if not candidates:
        raise CommunityError("Aucun compte actif correspondant sur ce serveur. Voir `/lol_compte add`.")
    if len(candidates) > 1:
        names = ", ".join(r.name for r in candidates[:8])
        raise CommunityError(f"Précise le compte au format Pseudo#TAG parmi {names}.")
    return candidates[0]


def _lol(conn, players, season, start, end):
    # Le filtre de période suit lag() afin de garder le rang précédant le premier match.
    # Pour un bilan daté on ne lit que les matchs de la semaine et un antécédent par joueur.
    params = dict(ids=list(players), season=season, start=start, end=end)
    if start:
        selection = """
            SELECT m.* FROM matchs m WHERE m.joueur=ANY(:ids) AND m.mode='RANKED'
                AND m.datetime>=:start AND m.datetime<:end
            UNION ALL
            SELECT prev.* FROM unnest(CAST(:ids AS bigint[])) AS a(id)
            CROSS JOIN LATERAL (
                SELECT m.* FROM matchs m WHERE m.joueur=a.id AND m.mode='RANKED' AND m.datetime<:start
                ORDER BY m.datetime DESC,m.id DESC LIMIT 1
            ) prev
        """
    else:
        selection = """
            SELECT m.* FROM matchs m WHERE m.joueur=ANY(:ids) AND m.mode='RANKED'
              AND m.season=:season AND m.datetime<:end
        """
    has_records = conn.scalar(text("SELECT to_regclass('match_records')")) is not None
    preferences = ""
    scopes = "e->>'scope' IN ('general','alltime')"
    if has_records and conn.scalar(text("SELECT to_regclass('records_preferences')")):
        preferences = """
            JOIN tracker t ON t.id_compte=r.joueur
            LEFT JOIN records_preferences pref ON pref.discord::text=t.discord::text
        """
        scopes = """((e->>'scope'='general' AND coalesce(pref.show_season,true))
                   OR (e->>'scope'='alltime' AND coalesce(pref.show_alltime,true)))"""
    records = f"""(SELECT count(DISTINCT e->>'category')
           FROM match_records r CROSS JOIN LATERAL jsonb_array_elements(r.data->'entries') e
           {preferences}
           WHERE r.match_id=g.match_id AND r.joueur=g.joueur AND e->>'place'='1'
             AND {scopes} AND e->>'is_tie'='false')""" if has_records else "0"
    query = f"""
        WITH dedup AS (
            SELECT DISTINCT ON (joueur, match_id) joueur, match_id, id, season,
                datetime::timestamptz AS played, victoire, role, champion, kills, deaths, assists,
                mvp, upper(tier || ' ' || rank) AS ranking, lp
            FROM ({selection}) history WHERE victoire IS NOT NULL
            ORDER BY joueur,match_id,id DESC
        ), ranked AS (
            SELECT *, lag(ranking) OVER w AS previous_rank, lag(lp) OVER w AS previous_lp,
                   lag(season) OVER w AS previous_season
            FROM dedup WINDOW w AS (PARTITION BY joueur ORDER BY played,id)
        )
        SELECT g.*, {records} AS records FROM ranked g
        {"WHERE g.played>=:start" if start else ""}
        ORDER BY played,id
    """
    for game in conn.execute(text(query), params):
        players[game.joueur].games.append(game)
    if not start:
        for r in conn.execute(text(f"""
            SELECT "index" AS id,tier,rank,"LP" FROM suivi_s{int(season)} WHERE "index"=ANY(:ids)
        """), params):
            players[r.id].lol_rank = rank_label(r.tier, r.rank, r.LP)


def _tft(conn, players, number, start, end):
    # La migration TFT peut encore être en cours lorsque les extensions démarrent.
    if not conn.scalar(text("""
        SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('trackertft_stats')
                      AND attname='played_at' AND NOT attisdropped)
    """)):
        if start:
            raise CommunityError("Le suivi TFT est en cours de préparation. Réessaie dans quelques minutes.")
        return
    params = dict(ids=list(players), number=number, start=start, end=end)
    where = ("s.played_at>=:start AND s.played_at<:end" if start else 's."set"=:number')
    for r in conn.execute(text(f"""
        SELECT t.tracker_id, p.tier, p.rank, p."LP", p."index" AS profile_id,
               s.match_id,s.top,s.played_at
        FROM trackertft t LEFT JOIN suivitft p ON p."index"=t.id_compte
        LEFT JOIN trackertft_stats s ON s.joueur=t.id_compte AND s.mode='RANKED'
             AND s.top BETWEEN 1 AND 8 AND {where}
        WHERE t.tracker_id=ANY(:ids)
        ORDER BY s.played_at NULLS FIRST, s.match_id
    """), params):
        player = players[r.tracker_id]
        if r.profile_id is not None:
            player.tft_rank = rank_label(r.tier, r.rank, r.LP)
        if r.match_id:
            player.tft.append(r)


def _boards(conn, guild, viewer, owners, start):
    # Les bilans publics ne doivent même pas énumérer les ligues sur invitation.
    if not conn.scalar(text("""
        SELECT to_regclass('fantasy.round_report') IS NOT NULL AND EXISTS(
            SELECT FROM pg_attribute WHERE attrelid=to_regclass('fantasy.league')
                AND attname='invite_digest' AND NOT attisdropped)
    """)):
        return [], []
    boards = []
    leagues = conn.execute(text("""
        SELECT l.id,l.name,l.status,l.scoring_mode,l.invite_digest FROM fantasy.league l
        WHERE l.guild_id=:guild AND l.status IN ('active','finished')
          AND (l.invite_digest IS NULL OR EXISTS (SELECT FROM fantasy.manager v
              WHERE v.league_id=l.id AND v.enrolled AND v.discord_user_id=:viewer))
          AND ( :all_leagues OR EXISTS (SELECT FROM fantasy.manager m WHERE m.league_id=l.id
              AND m.enrolled AND m.discord_user_id=ANY(:owners)))
        ORDER BY l.id DESC
    """), dict(guild=guild, viewer=viewer, all_leagues=owners is None, owners=owners or [])).all()
    for league in leagues:
        try:
            with conn.begin_nested():
                check_view(conn, league, viewer)
                boards.append(_build(conn, league, _current_season_row(conn, league.id)))
        except FantasyServiceError:
            log.warning("Classement indisponible pour la ligue %s", league.id, exc_info=True)
    archives = []
    if start and owners is None:
        # Les places peuvent avoir changé de propriétaire depuis la fin du split.
        archives = conn.execute(text("""
            SELECT l.name, a.summary->'weekly'->:stamp AS scores
            FROM fantasy.season_archive a JOIN fantasy.season s ON s.id=a.season_id
            JOIN fantasy.league l ON l.id=s.league_id
            WHERE l.guild_id=:guild AND l.invite_digest IS NULL AND l.status<>'cancelled'
              AND a.summary->'weekly'->:stamp IS NOT NULL
            ORDER BY s.id DESC
        """), dict(guild=guild, stamp=str(int(start.timestamp())))).all()
    return boards, archives


def read(engine, guild, viewer, targets=(None,), *, window=None, owner=None):
    """Une seule vue cohérente des données. Une fenêtre désigne un bilan hebdomadaire."""
    with engine.begin() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        rows = accounts(conn, guild)
        if targets is not None:
            rows = [select_account(rows, target, owner or viewer) for target in targets]
            if len({r.id for r in rows}) != len(rows):
                raise CommunityError("Choisis deux comptes différents.")
        players = {r.id: Player(r.id, int(r.owner) if str(r.owner).isdigit() else 0, r.name) for r in rows}
        start, end = window or (None, datetime.now(timezone.utc))
        settings = dict(conn.execute(text("""
            SELECT parametres,value FROM settings WHERE parametres IN ('saison','set_tft')
        """)).all())
        season, number = int(settings["saison"]), int(settings["set_tft"])
        ranks = {r.rank: int(r.id) for r in conn.execute(text("SELECT rank,id FROM data_rank_soloq"))}
        if players:
            _lol(conn, players, season, start, end)
            if rows[0].tft_enabled:
                _tft(conn, players, number, start, end)
            else:
                for p in players.values():
                    p.tft_rank = "Module désactivé"
        owners = None if targets is None else [p.owner for p in players.values()]
        boards, archives = _boards(conn, guild, None if window else viewer, owners, start)
        return Snapshot(list(players.values()), season, number, ranks, boards, end, archives)


def lol_summary(p):
    if not p.games:
        return "Aucune partie classée enregistrée."
    n = len(p.games)
    return (f"{p.wins} V · {n-p.wins} D · {100*p.wins/n:.1f} % de victoires\n"
            f"{p.mvps} MVP · {p.records} records battus · série de {p.streak} V")


def tft_summary(p):
    if not p.tft:
        return "Aucune partie classée enregistrée."
    n = len(p.tft)
    return (f"{n} parties · place moyenne {mean(p.positions):.2f}\n"
            f"{p.positions.count(1)} Top 1 · {100*sum(v <= 4 for v in p.positions)/n:.1f} % de Top 4")


def fantasy_summary(board, owner):
    line = dict(board.table)[owner]
    place = 1 + sum(tie_break(other) > tie_break(line) for _, other in board.table)
    provisional = " (provisoire)" if any(not week.closed for week, _ in board.rounds) else ""
    return (f"**{board.name}** · #{place}/{len(board.table)} en duels · "
            f"{line[1]} V / {line[2]} N / {line[3]} D\n"
            f"{dict(board.totals)[owner]:.2f} pts Fantasy{provisional}")


def signed(delta):
    return f"{delta:+d} LP" if delta is not None else "Écart indisponible"
