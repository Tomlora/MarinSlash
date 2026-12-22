"""Bilan 24 h et sélection Discord sans connexion à Riot, au bot ou à sa base."""
import asyncio
from collections import namedtuple
from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import interactions
import pandas as pd

from fonctions import lol_daily
from fonctions.lol_lp import rank_change
from fonctions.lol_season import season_activity
from test_match_async import method


END = datetime(2026, 12, 19, 6, 0, 0, 123456, tzinfo=timezone.utc)
ICONS = {"Ahri": "<:Ahri:123456789012345678>", "Lux": "<:Lux:223456789012345678>"}
Game = namedtuple("Game", "victoire champion kills deaths assists score")


def publish(active=True):
    """Exécuter le vrai bilan, dont la remise à zéro des compteurs avant l'envoi."""
    channel = SimpleNamespace(send=AsyncMock())
    bot = SimpleNamespace(fetch_guild=AsyncMock(return_value=SimpleNamespace(id=42)),
                          fetch_channel=AsyncMock(return_value=channel))
    player = dict(riot_id="Marin", riot_tagline="EUW", tier="GOLD", rank="II", LP=80,
                  tier_jour="GOLD", rank_jour="II", LP_jour=60, wins=12, losses=5,
                  wins_jour=10 if active else 12, losses_jour=4 if active else 5)
    accounts = {
        1: player,
        2: dict(player, riot_tagline="FR", wins_jour=12, losses_jour=5, LP_jour=70, LP=70),
        3: dict(player, riot_id="SansHistorique", LP_jour=50, LP=50),
    }

    def read(sql, params=None, **kwargs):
        if "tracker.id_compte" in sql:
            return pd.DataFrame(accounts).rename_axis("id_compte", axis=1)
        if "AVG(ms.score)" in sql or "best_score" in sql:
            return pd.DataFrame()
        if "SELECT victoire" in sql:
            assert params["id_compte"] != 2
            if params["id_compte"] == 3:
                return pd.DataFrame()
            return pd.DataFrame({"victoire": [True, False, True], "fin_bilan": [END]*3}).T
        assert "classement_euw" in sql
        return pd.DataFrame({"classement_euw": [1]}).T

    report = method(
        "_update_24h", lol_daily=lol_daily, fetch_rows=lambda sql: [(42,)], lire_bdd_perso=read,
        chan_discord=lambda guild: SimpleNamespace(tracklol=8), datetime=datetime, Version="test",
        aiohttp=SimpleNamespace(ClientSession=Mock()), emote_rank_discord={"GOLD": "🥇"},
        label_tier=lambda _: 1, label_rank=lambda _: 1, dict_rankid={"GOLD II": 3},
        rank_change=rank_change, requete_perso_bdd=Mock(), sauvegarde_bdd=Mock(),
    )
    update = method("update_24h", season_activity=season_activity, resolve_season=AsyncMock(return_value=16))
    cog = SimpleNamespace(bot=bot)
    cog._update_24h = report.__get__(cog)
    asyncio.run(update(cog))
    channel.send.assert_awaited_once()
    return channel.send.call_args.kwargs


def test_original_public_fields_and_only_active_players_are_selectable():
    message = publish()
    embed = message["embeds"]
    assert embed.title == "🎮 Suivi LOL"
    assert embed.description == "📊 **6** games jouées — **4**W / **2**L (67% WR)"
    assert len(embed.fields) == 3
    assert embed.fields[0].value == "🟩🟥🟩\n  **2W / 1L** (67%)\n**+20 LP** — Total : 80 LP (12W 5L)"
    assert embed.fields[1].value == "**0 LP** — Total : 70 LP (12W 5L)"
    menu = message["components"]
    assert menu.custom_id == lol_daily.MENU_ID
    assert [o.label for o in menu.options] == ["Marin#EUW"]
    assert publish(active=False)["components"] is None


def context():
    # Le callback retrouve le menu depuis le message Discord, pas depuis un cache de bilans.
    menu = interactions.StringSelectMenu.from_dict(publish()["components"].to_dict())
    return SimpleNamespace(component=menu, guild_id=42, values=[menu.options[0].value],
                           defer=AsyncMock(), send=AsyncMock())


def test_private_detail_uses_report_period_server_and_exact_participant(monkeypatch):
    ctx = context()

    def fetch(sql, params):
        ctx.defer.assert_awaited_once_with(ephemeral=True)
        assert params == dict(joueur=1, server_id=42, debut=END-timedelta(hours=24), fin=END)
        with sqlite3.connect(":memory:") as db:
            db.executescript("""
                CREATE TABLE tracker(id_compte, server_id, activation, banned);
                CREATE TABLE matchs(id, match_id, joueur, id_participant, mode, datetime,
                                    victoire, champion, kills, deaths, assists);
                CREATE TABLE match_scoring(match_id, player_index, score);
                INSERT INTO tracker VALUES (1,42,1,0),(2,42,1,0);
                INSERT INTO matchs VALUES
                    (1,'a',1,5,'RANKED','2026-12-18 07:00',1,'Ahri',12,0,9),
                    (2,'b',1,0,'RANKED','2026-12-19 01:00',0,'Lux',1,7,5),
                    (3,'c',1,5,'RANKED','2026-12-19 05:00',1,'Ahri',6,2,12),
                    (4,'d',1,0,'RANKED','2026-12-19 07:00',1,'Ahri',1,2,3),
                    (5,'e',1,0,'RANKED','2026-12-18 05:00',0,'Ahri',1,2,3),
                    (6,'f',1,0,'ARAM','2026-12-19 02:00',1,'Ahri',1,2,3),
                    (7,'a',2,0,'RANKED','2026-12-18 07:00',0,'Lux',1,2,3);
                INSERT INTO match_scoring VALUES ('a',0,9.9),('a',5,8.4),('b',0,5.2);
            """)
            bounds = {k: v.isoformat(" ") if isinstance(v, datetime) else v for k,v in params.items()}
            assert not db.execute(sql, dict(bounds, server_id=43)).fetchall()
            return [Game(*row) for row in db.execute(sql, bounds)]

    monkeypatch.setattr(lol_daily, "fetch_rows", fetch)
    callback = method("daily_player", lol_daily=lol_daily, _champion_icon=ICONS.get)
    asyncio.run(callback(None, ctx))
    ctx.send.assert_awaited_once()
    assert ctx.send.call_args.kwargs["ephemeral"] is True
    detail = ctx.send.call_args.kwargs["embeds"]
    assert "n° 2 → n° 1" in detail.description
    assert "6,8/10" in detail.fields[0].value
    assert detail.fields[1].value.splitlines() == [
        "🟩 <:Ahri:123456789012345678> `12/0/9` · **8,4/10** ★",
        "🟥 <:Lux:223456789012345678> `1/7/5` · **5,2/10**",
        "🟩 <:Ahri:123456789012345678> `6/2/12` · **—**",
    ]


def test_unlisted_player_and_unavailable_games_stay_private(monkeypatch):
    fetch = Mock(return_value=[])
    monkeypatch.setattr(lol_daily, "fetch_rows", fetch)
    ctx = context()
    ctx.values = [ctx.values[0].replace("1|", "2|", 1)]
    asyncio.run(lol_daily.show_player(ctx, ICONS.get))
    fetch.assert_not_called()
    ctx.send.assert_awaited_once_with("Ce joueur ne figure pas dans ce bilan.", ephemeral=True)
    ctx = context()
    asyncio.run(lol_daily.show_player(ctx, ICONS.get))
    ctx.send.assert_awaited_once_with("Aucune partie disponible pour ce bilan.", ephemeral=True)


def test_large_history_preserves_lines_and_discord_limits(monkeypatch):
    ctx = context()
    games = [Game(True, "Ahri", 10, 4, 17, 10.0)] * 110
    monkeypatch.setattr(lol_daily, "fetch_rows", Mock(return_value=games))
    asyncio.run(lol_daily.show_player(ctx, ICONS.get))
    total = 0
    for call in ctx.send.await_args_list:
        assert call.kwargs["ephemeral"]
        embed = call.kwargs["embeds"]
        assert len(embed) <= 6000 and len(embed.fields) <= 25
        for field in embed.fields:
            assert len(field.value) <= 1024
            total += field.value.count("🟩")
    assert total == len(games)
