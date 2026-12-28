"""Lectures web. Les droits et règles du jeu restent dans fonctions.fantasy."""
from sqlalchemy import text

from fonctions.fantasy import calendar, cards, database, demo, insights, lineups, planning, market, service, trades
from fonctions.fantasy.matchups import round_robin
from fonctions.fantasy.models import RosterSlot, STARTER_SLOTS
from fonctions.fantasy.panel import PAGES
from fonctions.fantasy.service import FantasyServiceError
from fonctions.fantasy.standings import standings
from .actions import number


REPORTS = {k: v for k, v in PAGES.items() if k not in {"accueil", "calendrier", "marche", "classement"}}
STATUS = {"registration": "Inscriptions", "draft": "Draft", "active": "En jeu", "finished": "Terminée"}
ROLES = [s.value for s in (*STARTER_SLOTS, RosterSlot.TEAM)]


def guild_for(league_id, allowed):
    with database.transaction() as conn:
        return conn.scalar(text("SELECT guild_id FROM fantasy.league WHERE id=:id AND guild_id=ANY(:guilds)"),
                           {"id": league_id, "guilds": list(allowed)})


def home(guild, user):
    # Inclut les saisons terminées pour pouvoir ouvrir un nouveau split.
    with database.transaction() as conn:
        rows = conn.execute(text("""
            SELECT l.id,l.name,l.status,l.max_managers,l.invite_digest IS NOT NULL AS private,
                   count(m.id) AS managers, bool_or(m.discord_user_id=:user) AS mine
            FROM fantasy.league l JOIN fantasy.manager m ON m.league_id=l.id AND m.enrolled
            WHERE l.guild_id=:guild AND l.status<>'cancelled'
            GROUP BY l.id
            HAVING bool_or(m.discord_user_id=:user) OR (l.status='registration' AND l.invite_digest IS NULL)
            ORDER BY mine DESC,l.id DESC
        """), dict(guild=guild, user=user)).all()
    return dict(leagues=rows, cal=calendar.get_calendar())


def roster(keys, query):
    user = keys["discord_user_id"]
    target = number(query, "manager", user)
    lineup = lineups.get_lineup(**keys, target=target)
    cal = lineup.calendar
    board = standings(**keys)
    mid = next((i for i, u in board.users.items() if u == target), None)
    if mid is None:
        raise FantasyServiceError("Effectif modifié. Actualise la page.")
    points = dict(board.totals)[target]
    rank = 1 + sum(score > points for _, score in board.totals)
    index = next((i for i, (w, _) in enumerate(board.rounds) if w.starts_at == cal.start), len(board.rounds))
    cycle = round_robin(list(board.users))
    pair = next(p for p in cycle[index % len(cycle)] if mid in (p.manager1_id, p.manager2_id))
    rival = board.users.get(pair.manager2_id if mid == pair.manager1_id else pair.manager1_id)
    alerts = []
    if cal.matches:
        with database.transaction() as conn:
            season = service._current_season_row(conn, keys["league_id"])
            alerts = insights.warnings(conn, season.id, mid, cal)
    order = (*STARTER_SLOTS, RosterSlot.TEAM, RosterSlot.BENCH)
    entries = sorted(lineup.entries, key=lambda e: order.index(e.slot))
    plan = None
    if target == user and cal.locked:
        try:
            plan = planning.plan(**keys)
        except FantasyServiceError as exc:
            plan = str(exc)
    return dict(entries=entries, lineup=lineup, cal=cal, target=target, rank=rank, points=points,
                rank_count=len(board.users), rival=rival, alerts=alerts, plan=plan, day=index + 1)


def draft(keys, query, league, member):
    user = keys["discord_user_id"]
    board = service.get_draft_board(league_id=keys["league_id"], guild_id=keys["guild_id"], viewer=user)
    kind = "team" if query.get("kind") == "team" else "player"
    q = query.get("q", "")[:80]
    page = number(query, "page", 1, high=10000)
    options = []
    favorites = []
    configured = False
    if member and league.status in ("registration", "draft"):
        options = service.available_assets(league.league_id, keys["guild_id"], kind, q, viewer=user,
                                           preparing=True, limit=26, offset=(page - 1) * 25)
        with database.transaction() as conn:
            mid = service.member_id(conn, league.league_id, user)
            configured = bool(service._league_row(conn, league.league_id, keys["guild_id"]).channel_id)
            favorites = conn.execute(text("""
                SELECT kind,name FROM fantasy.preference WHERE season_id=:s AND manager_id=:m ORDER BY id
            """), dict(s=league.season_id, m=mid)).all()
    return dict(draft=board, kind=kind, options=options[:25], favorites=favorites, q=q,
                page=page, has_next=len(options)>25, announcements=configured)


def exchanges(keys, query, league):
    user = keys["discord_user_id"]
    others = [m.discord_user_id for m in league.managers if m.discord_user_id != user]
    recipient = number(query, "recipient", others[0] if others else 0)
    if recipient not in others:
        raise FantasyServiceError("Choisis un autre manager.")
    page = number(query, "page", 1, high=10000)
    return dict(recipient=recipient, mine=trades.asset_choices(**keys, owner=user, search=""),
                theirs=trades.asset_choices(**keys, owner=recipient, search=""),
                pending=trades.list_trades(**keys, page=page),
                history=trades.list_trades(**keys, page=page, history=True), page=page)


def ranking(keys, query):
    board = standings(**keys)
    day = number(query, "journee", len(board.rounds), high=max(1, len(board.rounds)))
    return dict(board=board, day=day)


def card(keys, query, names):
    view = query.get("carte", "equipe")
    user = keys["discord_user_id"]
    if view == "equipe" and not query.get("journee"):
        lineup = lineups.get_lineup(**keys)
        league = service.get_league(league_id=keys["league_id"], guild_id=keys["guild_id"], viewer=user)
        return cards.composition(league.name, names[user], cards.lineup_assets(lineup))
    board = standings(**keys)
    day = number(query, "journee", len(board.rounds), high=len(board.rounds))
    if view == "resultats":
        return cards.results(board, day, {u: names.get(u, "Manager") for u in board.users.values()})
    mid = next((i for i, u in board.users.items() if u == user), None)
    assets = board.rounds[day - 1][0].data.get(str(mid)) if mid and day else None
    if not assets:
        raise FantasyServiceError("Composition indisponible.")
    return cards.composition(board.name, names[user], assets, f"JOURNÉE {day}")


def page_data(view, keys, query, league, member):
    if view == "equipe":
        return roster(keys, query)
    if view == "draft":
        return draft(keys, query, league, member)
    if view == "echanges":
        return exchanges(keys, query, league)
    if view == "classement":
        return ranking(keys, query)
    if view == "calendrier":
        offset = number(query, "semaine", -1, low=0, high=52)
        return dict(offset=offset, cal=calendar.get_calendar(None if offset < 0 else offset))
    if view == "marche":
        items = market.market(**keys, query=query.get("q", "")[:80], role=query.get("role", ""),
                              code=query.get("code", ""))
        mine = trades.asset_choices(**keys, owner=keys["discord_user_id"], search="")
        return dict(pool=items, mine=mine)
    if view == "joueurs":
        names = [query[k] for k in ("nom", "comparer") if query.get(k)]
        return dict(choices=insights.player_search(query.get("q", "")[:80]),
                    profile=insights.profiles(names) if names else "")
    if view == "bilan":
        report = query.get("vue", "direct")
        if report not in REPORTS:
            raise FantasyServiceError("Vue inconnue.")
        page = number(query, "page", 1, high=10000)
        day = number(query, "journee", 0, high=999)
        data = dict(report=report, page=page, day=day)
        try:
            data["body"] = insights.report(**keys, view=report, page=page, number=day or None)
        except FantasyServiceError as exc:
            data["body"] = str(exc)
        return data
    if view == "gestion":
        with database.transaction() as conn:
            info = service._league_row(conn, league.league_id, keys["guild_id"])
            excluded = []
            if info.owner_discord_id == keys["discord_user_id"]:
                excluded = conn.scalars(text("SELECT discord_user_id FROM fantasy.manager WHERE league_id=:l AND excluded"),
                                        dict(l=league.league_id)).all()
        return dict(private=bool(info.invite_digest), channel=info.channel_id, excluded=excluded)
    return {}


def simulate(query):
    count = number(query, "managers", 4, low=2, high=8)
    weeks = number(query, "journees", 6, high=52)
    board, names, body = demo.simulate(count, weeks)
    if query.get("carte") == "resultats":
        return cards.results(board, weeks, names)
    if query.get("carte") == "equipe":
        return cards.composition(board.name, names[1], board.rounds[-1][0].data["1"])
    return dict(board=board, day=weeks, count=count, names=names, body=body)
