"""Suivi commun LoL/TFT, sans appels Riot ni connexion Discord."""
import asyncio
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from fonctions import tft_accounts


def test_same_name_requires_tag():
    players = [SimpleNamespace(riot_id="marin", riot_tagline=tag, tft_id=i)
               for i, tag in enumerate(["FR", "EUW"])]
    with pytest.raises(ValueError, match="Pseudo#TAG"):
        tft_accounts.find_account(players, "Marin")
    assert tft_accounts.find_account(players, "Ma Rin #fr") is players[0]
    assert tft_accounts.find_account(players[:1], "Marin") is players[0]
    with pytest.raises(ValueError, match="introuvable"):
        tft_accounts.find_account(players, "Marin#ABC")


@pytest.fixture
def cog(monkeypatch):
    def load(name):
        path = Path(__file__).parents[1] / (name.replace(".", "/") + ".py")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    url = os.environ.get("TFT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Base PostgreSQL TFT de test non configurée")
    assert make_url(url).database == "tft_test"
    monkeypatch.setenv("API_SQL", url)
    monkeypatch.setenv("API_tft", "key-tft")
    monkeypatch.setitem(sys.modules, "utils.params", SimpleNamespace(
        Version="test", set_tft=16, api_key_lol="key-lol"))
    monkeypatch.setitem(sys.modules, "utils.emoji", SimpleNamespace(
        emote_champ_discord={}, emote_rank_discord={"GOLD": "or"}))
    monkeypatch.setitem(sys.modules, "utils.lol", SimpleNamespace(dict_rankid={"GOLD I": 16}))
    monkeypatch.setitem(sys.modules, "fonctions.channels_discord", SimpleNamespace(
        chan_discord=lambda guild: SimpleNamespace(tft=guild + 100)))
    db = load("fonctions.gestion_bdd")
    module = load("cogs.tft")
    db.requete_perso_bdd("""
        CREATE TEMP TABLE tracker (
            id_compte BIGINT PRIMARY KEY, server_id BIGINT, puuid TEXT, riot_id TEXT,
            riot_tagline TEXT, activation BOOLEAN DEFAULT true, banned BOOLEAN DEFAULT false,
            "R" INT DEFAULT 10, "G" INT DEFAULT 20, "B" INT DEFAULT 30);
        CREATE TEMP TABLE channels_module (server_id BIGINT, activation BOOLEAN,
            league_ranked BOOLEAN, league_tft BOOLEAN DEFAULT true);
        CREATE TEMP TABLE trackertft (
            id_compte SERIAL PRIMARY KEY, "index" TEXT UNIQUE, id TEXT NOT NULL, puuid TEXT UNIQUE);
        CREATE TEMP TABLE suivitft ("index" INT PRIMARY KEY, tier TEXT, rank TEXT, "LP" INT);
        CREATE TEMP TABLE trackertft_stats (
            joueur INT, match_id TEXT, mode TEXT, top INT, gold INT, level INT,
            dmg INT, last_round TEXT, "set" INT, PRIMARY KEY (joueur, match_id));
        INSERT INTO channels_module VALUES (1,true,true),(2,true,true),(3,true,false),(4,false,true);
        INSERT INTO tracker (id_compte,server_id,puuid,riot_id,riot_tagline) VALUES
            (10,1,'lol-10','marin','FR'), (11,2,'lol-11','marin','EUW'),
            (12,1,'lol-12','off','FR'), (13,1,'lol-13','banned','FR'),
            (14,3,'lol-14','module','FR'), (15,4,'lol-15','guild','FR');
        UPDATE tracker SET activation=false WHERE id_compte=12;
        UPDATE tracker SET banned=true WHERE id_compte=13;
        INSERT INTO trackertft ("index", id, puuid) VALUES
            ('ancien','EUW1_1','tft-10'), ('marin','EUW1_2','other');
        INSERT INTO suivitft VALUES (1, 'GOLD', 'I', 56);
        INSERT INTO trackertft_stats (joueur,match_id,top,gold,level,dmg,"set")
            VALUES (1,'EUW1_1',2,3,8,90,16);
    """)
    tft_accounts.ensure_schema(db.engine)
    tft_accounts.ensure_schema(db.engine)
    yield module
    db.engine.dispose()


def test_preserve_tft_history_and_guild_scope(cog):
    engine = cog.engine
    assert {p.tracker_id for p in tft_accounts.accounts(engine)} == {10, 11}
    ctx = SimpleNamespace(guild_id=1, send=AsyncMock(), defer=AsyncMock())
    asyncio.run(cog.tft.tftlist.callback(None, ctx))
    assert ctx.send.call_args.kwargs["embeds"].description == "marin#FR"
    asyncio.run(cog.tft.tftstats.callback(None, ctx, "marin"))
    assert "en attente" in ctx.send.call_args.args[0]

    for _ in range(2):
        tft_accounts.link_account(engine, 10, "tft-10", "EUW1_99", {})
    cog.requete_perso_bdd("UPDATE tracker SET riot_id='nouveau' WHERE id_compte=10")
    player, = tft_accounts.accounts(engine, 1)
    assert (player.name, player.tft_id, player.last_match, player.LP) == ("nouveau#FR", 1, "EUW1_1", 56)
    asyncio.run(cog.tft.tftstats.callback(None, ctx, "nouveau#fr", 16))
    assert "**1** parties" in ctx.send.call_args.kwargs["embeds"].description
    asyncio.run(cog.tft.tftleaderboard.callback(None, ctx))
    assert "56 LP" in ctx.send.call_args.kwargs["embeds"].description
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM trackertft")) == 2
    cog.requete_perso_bdd("UPDATE tracker SET activation=false WHERE id_compte=10")
    assert tft_accounts.accounts(engine, 1) == []


@pytest.mark.parametrize("history", [[], ["EUW1_5"]])
def test_first_sync_then_new_game(cog, history):
    player, = tft_accounts.accounts(cog.engine, 2)
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, bot)
    cog.riot_get = AsyncMock(side_effect=[
        {"gameName": "Ma Rin", "tagLine": "EUW"}, {"puuid": "tft-11"}, history,
        *([[{"queueType": "RANKED_TFT", "tier": "GOLD", "rank": "I", "leaguePoints": 32}]]
          if history else []),
    ])
    asyncio.run(obj.update_player(player, None))
    assert cog.riot_get.await_args_list[0].kwargs["key"] == "key-lol"
    assert cog.riot_get.await_args_list[1].args[1].endswith("Ma%20Rin/EUW")
    player, = tft_accounts.accounts(cog.engine, 2)
    assert player.puuid == "tft-11" and player.tft_id != 1
    assert player.LP == (32 if history else 0)
    cog.get_matchs_by_puuid = AsyncMock(return_value=history)
    asyncio.run(obj.update_player(player, None))
    bot.fetch_channel.assert_not_awaited()

    cog.get_matchs_by_puuid.return_value = ["EUW1_6"]
    obj.stats_tft = AsyncMock(return_value="recap")
    bot.fetch_channel.return_value.send.side_effect = RuntimeError("Discord")
    with pytest.raises(RuntimeError):
        asyncio.run(obj.update_player(player, None))
    assert tft_accounts.accounts(cog.engine, 2)[0].last_match == player.last_match
    bot.fetch_channel.return_value.send.side_effect = None
    asyncio.run(obj.update_player(player, None))
    bot.fetch_channel.assert_awaited_with(102)
    bot.fetch_channel.return_value.send.assert_awaited_with(embeds="recap")
    player, = tft_accounts.accounts(cog.engine, 2)
    assert player.last_match == "EUW1_6"
    asyncio.run(obj.update_player(player, None))
    assert bot.fetch_channel.await_count == 2


def test_one_failed_account_does_not_block_the_next(cog):
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, None)
    cog.resolve_tft_puuid = AsyncMock(side_effect=[TimeoutError(), "second"])
    cog.get_matchs_by_puuid = AsyncMock(return_value=[])
    asyncio.run(cog.tft.updatetft.callback(obj))
    players = tft_accounts.accounts(cog.engine)
    assert [p.puuid for p in players].count("second") == 1
    assert [p.puuid for p in players].count(None) == 1


def test_full_recap_uses_tft_id_for_all_writes(cog):
    tft_accounts.link_account(cog.engine, 10, "tft-10", "EUW1_1", {})
    player, = tft_accounts.accounts(cog.engine, 1)
    cog.get_matchs_by_puuid = AsyncMock(return_value=["EUW1_9"])
    cog.get_data_trait = AsyncMock(return_value=[])
    participant = dict(
        puuid="tft-10", placement=1, last_round=36, level=8, gold_left=12,
        total_damage_to_players=124,
        traits=[dict(name="Set16_Test", tier_current=2, tier_total=3, num_units=4)],
        units=[dict(character_id="TFT16_Test", tier=2, rarity=1)])
    info = dict(queue_id=1100, tft_set_number=16, game_length=1900, participants=[participant])
    cog.riot_get = AsyncMock(side_effect=[
        {"info": info, "metadata": {"match_id": "EUW1_9"}},
        [{"queueType": "RANKED_TFT_DOUBLE_UP"},
         dict(queueType="RANKED_TFT", tier="GOLD", rank="I", leaguePoints=76, wins=5, losses=3)],
    ])
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, bot)
    saved = {}
    cog.sauvegarde_bdd = lambda df, table, mode: saved.update({table: df})
    asyncio.run(obj.update_player(player, None))
    cog.get_matchs_by_puuid.assert_awaited_once_with(None, "tft-10", count=1)
    embed = bot.fetch_channel.return_value.send.await_args.kwargs["embeds"]
    assert "MARIN#FR" in embed.title and "+20" in embed.fields[1].name
    assert set(saved) == {"trackertft_traits", "trackertft_mobs"}
    for frame in saved.values():
        assert frame["joueur"].tolist() == [1] and frame["id"].tolist() == ["EUW1_9"]
    player, = tft_accounts.accounts(cog.engine, 1)
    assert (player.last_match, player.LP) == ("EUW1_9", 76)
    with cog.engine.connect() as conn:
        assert conn.scalar(text("SELECT joueur FROM trackertft_stats WHERE match_id='EUW1_9'")) == 1


def test_disabled_tft_module_keeps_registered_accounts_without_polling(cog):
    cog.requete_perso_bdd("UPDATE channels_module SET league_tft=false")
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, None)
    obj.update_player = AsyncMock()
    asyncio.run(cog.tft.updatetft.callback(obj))
    obj.update_player.assert_not_awaited()
    player, = tft_accounts.accounts(cog.engine, 1)
    assert player.tracker_id == 10 and not player.tft_enabled
