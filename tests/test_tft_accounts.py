"""Suivi commun LoL/TFT, sans appels Riot ni connexion Discord."""
import asyncio
from collections import OrderedDict
from copy import deepcopy
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from fonctions import reliability, tft_accounts, tft_assets, tft_cards, tft_stats


def test_same_name_requires_tag():
    players = [SimpleNamespace(riot_id="marin", riot_tagline=tag, tft_id=i)
               for i, tag in enumerate(["FR", "EUW"])]
    with pytest.raises(ValueError, match="Pseudo#TAG"):
        tft_accounts.find_account(players, "Marin")
    assert tft_accounts.find_account(players, "Ma Rin #fr") is players[0]
    assert tft_accounts.find_account(players[:1], "Marin") is players[0]
    with pytest.raises(ValueError, match="introuvable"):
        tft_accounts.find_account(players, "Marin#ABC")


def test_riot_all_zero_or_missing_damage_is_unknown_but_individual_zero_is_valid():
    lobby = [{"total_damage_to_players": 0} for _ in range(8)]
    assert all(tft_stats.player_damage(p, lobby) is None for p in lobby)
    lobby[0] = {"totalDamageToPlayers": 126}
    assert tft_stats.player_damage(lobby[0], lobby) == 126
    assert tft_stats.player_damage(lobby[1], lobby) == 0
    for missing in (None, -1, "0"):
        assert tft_stats.player_damage(dict(total_damage_to_players=missing), lobby) is None
    assert tft_stats.player_damage({}, lobby) is None


def test_riot_french_catalogue_and_legacy_ids():
    assert tft_stats.label("DA_Jazz19_DigOnThis") == "Jazz Dig On This"
    assert tft_stats.label("DA_19_Ahri") == "Ahri"
    assert tft_stats.label("DA_Mosher19") == "Mosher"
    raw = {"data": {
        "Map/Shop/DA_18_Lux": dict(id="DA_18_Lux", name="Lux", image={"full": "Lux.png"}),
        "DA_Gnar19": dict(name="Gnar", image={"icon": "Gnar.png", "full": "Gnar_Splash.png"}),
        "DA_Fake": dict(name="À ignorer", image={"full": "https://example.org/a.png"}),
    }}
    catalog = dict(champion=tft_assets.index(raw, "16.24.1", "champion"))
    assert tft_assets.resolve(catalog, "champion", "DA_18_Lux")["icon"].endswith("/Lux.png")
    assert tft_assets.resolve(catalog, "champion", "DA_GNAR19")["icon"].endswith("/Gnar.png")
    assert not tft_assets.resolve(catalog, "champion", "DA_Fake")["icon"]
    assert tft_assets.resolve({}, "item", "TFT_Item_InfinityEdge") == dict(name="Infinity Edge", icon=None)


def test_patch_assets_download_cache_render_and_offline_fallback(monkeypatch):
    monkeypatch.setattr(tft_assets, "_FILES", OrderedDict())
    monkeypatch.setattr(tft_assets, "_ICONS", OrderedDict())
    session = MagicMock()
    sample = BytesIO()
    Image.new("RGB", (48, 48), "#E47201").save(sample, "PNG")

    def get(url, **kwargs):
        assert "headers" not in kwargs and url.startswith(tft_assets.CDN)
        document = ["16.24.1", "16.23.1"]
        if "/data/" in url:
            assert "/16.23.1/data/fr_FR/" in url
            kind = url.split("tft-")[-1].split(".")[0]
            document = {"data": {"DA_Test19": {"name": "Essai", "image": {"full": f"{kind}.png"}}}}
        response = MagicMock(status=200, json=AsyncMock(return_value=document),
                             read=AsyncMock(return_value=sample.getvalue()))
        return MagicMock(__aenter__=AsyncMock(return_value=response))

    session.get.side_effect = get
    catalog = asyncio.run(tft_assets.catalog(session, 19, "Version 16.23.245.1"))
    assert catalog["version"] == "16.23.1"
    assert asyncio.run(tft_assets.version(session, "TFT Unreal Version ?.?.?.?", 18)) == "16.22.1"
    assert asyncio.run(tft_assets.version(session, "", 19)) == "16.24.1"
    player = SimpleNamespace(tft_puuid="tft-10", name="Marin#FR")
    participants = full_lobby()["info"]["participants"]
    for p in participants:
        p.update(units=[dict(character_id="DA_Test19", tier=3, rarity=1, itemNames=["DA_Test19"])]*11,
                 traits=[dict(name="DA_Test19", num_units=4, tier_current=2)], augments=["DA_Test19"])
    rows = tft_cards.lobby(participants, player, catalog, {})
    assert rows[0]["augments"] == ["Essai"] and rows[0]["traits"][0]["name"] == "Essai"
    assert rows[-1]["units"][0]["items"][0]["name"] == "Essai"
    avatar = "16.23.1/img/profileicon/1.png"
    images = asyncio.run(tft_assets.images(session, rows, avatar))
    assert len(images) == 4 and session.get.call_count == 9
    assert asyncio.run(tft_assets.images(session, rows, avatar)) == images
    assert session.get.call_count == 9
    card = dict(rows=rows, avatar=avatar, match_id="EUW1_9", set_id=19, mode="Classé", minutes=24,
                last_round="5-4", gold=5, ranking=dict(tier="GOLD", title="Or IV | 53 LP (+29)", detail="Test"))
    with Image.open(BytesIO(tft_cards.recap(**card, images=images))) as image:
        assert image.getpixel((92, 87)) == (228, 114, 1)
        assert any(rgb == (255, 219, 67) for _, rgb in image.crop((350, 217, 1150, 245)).getcolors(30000))
    assert tft_cards.recap(**card, images={avatar: b"bad png"}).startswith(b"\x89PNG")
    session.get.side_effect = asyncio.TimeoutError()
    assert asyncio.run(tft_assets.images(session, [], "16.23.1/img/profileicon/2.png")) == {}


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
    monkeypatch.setattr(tft_assets, "catalog", AsyncMock(return_value={}))
    module.requete_perso_bdd = db.requete_perso_bdd
    reliability.ensure_schema(db.engine)
    db.requete_perso_bdd("""
        CREATE TEMP TABLE marin_sync (LIKE public.marin_sync INCLUDING ALL);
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
        CREATE TEMP TABLE trackertft_traits (
            "index" INT, name TEXT, tier_current INT, tier_total INT, num_units INT, joueur INT, id TEXT);
        CREATE TEMP TABLE trackertft_mobs (
            "index" INT, character_id TEXT, tier INT, rarity INT, joueur INT, id TEXT);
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
        tft_accounts.link_account(engine, 10, "tft-10", lol_puuid="lol-10")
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
    bot.fetch_channel.return_value.guild.id = player.server_id
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, bot)
    cog.riot_get = AsyncMock(side_effect=[
        {"gameName": "Ma Rin", "tagLine": "EUW"}, {"puuid": "tft-11"}, history,
        *([[{"queueType": "RANKED_TFT", "tier": "GOLD", "rank": "I", "leaguePoints": 32}]]
          if history else []),
    ])
    asyncio.run(obj.update_player(player, None))
    assert cog.riot_get.await_args_list[0].kwargs["key"] == "key-lol"
    assert cog.riot_get.await_args_list[0].args[1].endswith("/by-puuid/lol-11")
    assert cog.riot_get.await_args_list[1].kwargs["key"] == "key-tft"
    assert cog.riot_get.await_args_list[1].args[1].endswith("Ma%20Rin/EUW")
    assert "/by-puuid/tft-11/" in cog.riot_get.await_args_list[2].args[1]
    player, = tft_accounts.accounts(cog.engine, 2)
    assert player.tft_puuid == "tft-11" and player.tft_id != 1
    assert player.LP == (32 if history else 0)
    cog.get_matchs_by_puuid = AsyncMock(return_value=history)
    asyncio.run(obj.update_player(player, None))
    bot.fetch_channel.assert_not_awaited()

    cog.get_matchs_by_puuid.return_value = ["EUW1_6"]
    cog.riot_get = AsyncMock(side_effect=[match_data("EUW1_6", "tft-11"), []])
    bot.fetch_channel.return_value.send.side_effect = RuntimeError("Discord")
    with pytest.raises(RuntimeError):
        asyncio.run(obj.update_player(player, None))
    assert tft_accounts.accounts(cog.engine, 2)[0].last_match == player.last_match
    bot.fetch_channel.return_value.send.side_effect = None
    player, = tft_accounts.accounts(cog.engine, 2)
    assert player.pending_recap["match_id"] == "EUW1_6"
    asyncio.run(obj.update_player(player, None))
    bot.fetch_channel.assert_awaited_with(102)
    assert player.pending_recap["embed"]["footer"]["text"].endswith("EUW1_6")
    assert "embeds" not in bot.fetch_channel.return_value.send.await_args.kwargs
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
    assert [p.tft_puuid for p in players].count("second") == 1
    assert [p.tft_puuid for p in players].count(None) == 1


@pytest.mark.parametrize("service", ["tft", "lol"])
def test_riot_retry_uses_the_quota_of_the_requested_service(cog, monkeypatch, service):
    session = MagicMock()
    limited = MagicMock(status=429, headers={"Retry-After": "12"})
    ok = MagicMock(status=200, headers={"X-App-Rate-Limit": "100:120"}, json=AsyncMock(return_value=[]))
    session.get.side_effect = [MagicMock(__aenter__=AsyncMock(return_value=r)) for r in (limited, ok)]
    monkeypatch.setattr(reliability, "limit", AsyncMock())
    monkeypatch.setattr(reliability, "quotas", MagicMock())
    monkeypatch.setattr(reliability, "cooldown", MagicMock())
    assert asyncio.run(cog.riot_get(session, "test", key=f"key-{service}")) == []
    assert reliability.limit.await_args_list == [call(service), call(service)]
    assert reliability.quotas.call_args_list == [call(service, limited.headers), call(service, ok.headers)]
    reliability.cooldown.assert_called_once_with(service, limited.headers)


def match_data(mid="EUW1_9", puuid="tft-10"):
    participant = dict(
        puuid=puuid, placement=1, last_round=36, level=8, gold_left=12,
        total_damage_to_players=124, profileIconId=123,
        traits=[dict(name="Set16_Test", tier_current=2, tier_total=3, num_units=4)],
        units=[dict(character_id="TFT16_Test", tier=2, rarity=1)])
    info = dict(queue_id=1100, tft_set_number=16, game_length=1900, participants=[participant])
    return {"info": info, "metadata": {"match_id": mid}}


def ranked():
    return [{"queueType": "RANKED_TFT_DOUBLE_UP"},
            dict(queueType="RANKED_TFT", tier="GOLD", rank="I", leaguePoints=76, wins=5, losses=3)]


def test_full_recap_uses_tft_id_for_all_writes(cog):
    tft_accounts.link_account(cog.engine, 10, "tft-10", lol_puuid="lol-10")
    player, = tft_accounts.accounts(cog.engine, 1)
    cog.get_matchs_by_puuid = AsyncMock(return_value=["EUW1_9"])
    cog.riot_get = AsyncMock(side_effect=[match_data(), ranked()])
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, bot)
    asyncio.run(obj.update_player(player, None))
    cog.get_matchs_by_puuid.assert_awaited_once_with(None, "tft-10", count=20)
    sent = bot.fetch_channel.return_value.send.await_args.kwargs
    assert "embeds" not in sent and sent["file"].file.getvalue().startswith(b"\x89PNG")
    assert cog.current_rank(player, ranked()[1], True)["title"] == "Or I | 76 LP (+20)"
    with cog.engine.connect() as conn:
        for table in ("trackertft_traits", "trackertft_mobs"):
            assert conn.execute(text(f"SELECT joueur, id FROM {table}")).all() == [(1, "EUW1_9")]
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


def tracker(cog, bot):
    obj = object.__new__(cog.tft)
    cog.tft.__init__(obj, bot)
    return obj


@pytest.mark.parametrize("same_key", [False, True])
def test_link_uses_current_riot_id_and_only_tft_puuid_for_history(cog, same_key):
    if same_key:
        cog.api_key_lol = cog.api_key_tft
    player, = tft_accounts.accounts(cog.engine, 1)
    cog.riot_get = AsyncMock(side_effect=[
        {"gameName": "Nouveau Nom", "tagLine": "FR"}, {"puuid": "tft-10"},
    ])
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    asyncio.run(tracker(cog, bot).update_player(player, None))
    lookup, resolve = cog.riot_get.await_args_list
    assert lookup.args[1].endswith("/by-puuid/lol-10") and lookup.kwargs["key"] == cog.api_key_lol
    assert resolve.args[1].endswith("/by-riot-id/Nouveau%20Nom/FR")
    assert resolve.kwargs["key"] == cog.api_key_tft
    player, = tft_accounts.accounts(cog.engine, 1)
    assert (player.lol_puuid, player.tft_puuid, player.tft_id) == ("lol-10", "tft-10", 1)
    assert (player.last_match, player.LP) == ("EUW1_1", 56)
    bot.fetch_channel.assert_not_awaited()


def test_no_fallback_to_lol_or_to_another_account(cog):
    player, = tft_accounts.accounts(cog.engine, 1)
    cog.riot_get = AsyncMock(side_effect=[{"gameName": "Marin", "tagLine": "FR"}, {}])
    with pytest.raises(ValueError, match="PUUID TFT"):
        asyncio.run(tracker(cog, None).update_player(player, None))
    assert tft_accounts.accounts(cog.engine, 1)[0].tft_id is None
    cog.api_key_tft = None
    with pytest.raises(ValueError, match="incomplets"):
        asyncio.run(cog.resolve_tft_puuid(None, player))
    assert cog.riot_get.await_count == 2

    with pytest.raises(ValueError, match="changé"):
        tft_accounts.link_account(cog.engine, 10, "tft-10", lol_puuid="obsolete")
    tft_accounts.link_account(cog.engine, 10, "tft-10", lol_puuid="lol-10")
    with pytest.raises(ValueError, match="déjà associé"):
        tft_accounts.link_account(cog.engine, 11, "tft-10", lol_puuid="lol-11")
    assert tft_accounts.accounts(cog.engine, 2)[0].tft_id is None


@pytest.fixture
def linked(cog):
    tft_accounts.link_account(cog.engine, 10, "tft-10", lol_puuid="lol-10")
    cog.get_matchs_by_puuid = AsyncMock(return_value=["EUW1_9", "EUW1_1"])
    return tft_accounts.accounts(cog.engine, 1)[0]


def test_retry_preserves_lp_and_imports_missed_games_once(cog, linked):
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    send = bot.fetch_channel.return_value.send
    send.side_effect = [RuntimeError("Discord"), SimpleNamespace(id=12)]
    cog.get_matchs_by_puuid.return_value = ["EUW1_9", "EUW1_8", "EUW1_1", "EUW1_0"]
    cog.riot_get = AsyncMock(side_effect=[match_data("EUW1_8"), match_data(), ranked()])
    with pytest.raises(RuntimeError, match="Discord"):
        asyncio.run(tracker(cog, bot).update_player(linked, None))
    first = send.await_args.kwargs["file"].file.getvalue()
    first_nonce = send.await_args.kwargs["nonce"]
    assert send.await_args.kwargs["enforce_nonce"]
    waiting, = tft_accounts.accounts(cog.engine, 1)
    card = waiting.pending_recap["card"]
    assert "+20" in card["ranking"]["title"] and "2 parties" in card["summary"]
    assert (waiting.last_match, waiting.LP, waiting.pending_recap["match_id"]) == ("EUW1_1", 56, "EUW1_9")

    # Simuler un redémarrage entre l'échec Discord et la reprise.
    restarted = tracker(cog, bot)
    cog.api_key_tft = None
    asyncio.run(restarted.update_player(waiting, None))
    assert send.await_args.kwargs["nonce"] == first_nonce
    assert send.await_args.kwargs["file"].file.getvalue() == first
    assert cog.riot_get.await_count == 3 and cog.get_matchs_by_puuid.await_count == 1
    done, = tft_accounts.accounts(cog.engine, 1)
    assert (done.last_match, done.LP, done.pending_recap) == ("EUW1_9", 76, None)
    asyncio.run(restarted.update_player(waiting, None))  # Lecture concurrente antérieure à la livraison.
    cog.api_key_tft = "key-tft"
    asyncio.run(restarted.update_player(done, None))
    assert send.await_count == 2
    with cog.engine.connect() as conn:
        assert conn.scalars(text("SELECT match_id FROM trackertft_stats ORDER BY match_id")).all() == [
            "EUW1_1", "EUW1_8", "EUW1_9"]
        for table in ("trackertft_traits", "trackertft_mobs"):
            assert conn.scalars(text(f"SELECT id FROM {table} ORDER BY id")).all() == ["EUW1_8", "EUW1_9"]


def test_missing_acknowledgment_keeps_tft_cursor(cog, linked):
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    bot.fetch_channel.return_value.guild.id = linked.server_id
    bot.fetch_channel.return_value.send.return_value = None
    cog.riot_get = AsyncMock(side_effect=[match_data(), ranked()])
    with pytest.raises(reliability.Incident, match="discord"):
        asyncio.run(tracker(cog, bot).update_player(linked, None))
    waiting, = tft_accounts.accounts(cog.engine, 1)
    assert waiting.pending_recap and waiting.last_match == linked.last_match


def test_paginated_recovery_resumes_after_complete_batch_and_sends_one_summary(cog, monkeypatch):
    render = MagicMock(wraps=tft_cards.recap)
    monkeypatch.setattr(tft_cards, "recap", render)
    tft_accounts.link_account(cog.engine, 10, "tft-10", lol_puuid="lol-10")
    player, = tft_accounts.accounts(cog.engine, 1)
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    matches = [f"EUW1_{i}" for i in range(2, 24)]
    games = [match_data(mid) for mid in matches]
    for game in games[1::2]:
        game["info"]["participants"][0]["placement"] = 8
    # Une partie se répète entre les pages, les parties avant le curseur restent ignorées.
    pages = [matches[::-1][:20], ["EUW1_4", "EUW1_3", "EUW1_2", "EUW1_1", "EUW1_0"]]
    cog.riot_get = AsyncMock(side_effect=[
        *pages, *games[:20], TimeoutError(), *pages, *games[20:], ranked(),
    ])
    with pytest.raises(TimeoutError):
        asyncio.run(tracker(cog, bot).update_player(player, None))
    assert tft_accounts.accounts(cog.engine, 1)[0] == player
    bot.fetch_channel.assert_not_awaited()
    with cog.engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM trackertft_stats")) == 21

    asyncio.run(tracker(cog, bot).update_player(player, None))
    paths = [call.args[1] for call in cog.riot_get.await_args_list]
    assert paths[0].endswith("start=0&count=20") and paths[1].endswith("start=20&count=20")
    assert [path.split("/")[-1] for path in paths[2:22]] == matches[:20]
    assert [path.split("/")[-1] for path in paths[-3:-1]] == matches[20:]
    sender = bot.fetch_channel.return_value.send
    sender.assert_awaited_once()
    assert "embeds" not in sender.await_args.kwargs
    summary = render.call_args.kwargs["summary"]
    assert "22 parties" in summary and "Moyenne 4.50" in summary
    assert "Top 1 × 11" in summary and "Top 4 × 11" in summary
    assert render.call_args.kwargs["match_id"] == "EUW1_23"
    done, = tft_accounts.accounts(cog.engine, 1)
    assert (done.last_match, done.LP, done.pending_recap) == ("EUW1_23", 76, None)
    with cog.engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM trackertft_stats")) == 23
        for table in ("trackertft_traits", "trackertft_mobs"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 22


def test_missing_channel_retries_without_riot_under_exclusive_lease(cog, linked):
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    obj = tracker(cog, bot)
    cog.requete_perso_bdd("UPDATE tracker SET activation=false WHERE id_compte=11")
    cog.riot_get = AsyncMock(side_effect=[match_data(), ranked()])
    cog.chan_discord = lambda guild: SimpleNamespace(tft=None)
    asyncio.run(cog.tft.updatetft.callback(obj))
    waiting, = tft_accounts.accounts(cog.engine, 1)
    assert waiting.pending_recap["match_id"] == "EUW1_9" and waiting.last_match == linked.last_match
    with cog.engine.connect() as conn:
        state = conn.execute(text("SELECT * FROM marin_sync")).one()
        assert state.error == "permission" and state.pending_since and state.retry_at

    cog.chan_discord = lambda guild: SimpleNamespace(tft=101)
    cog.api_key_tft = None
    asyncio.run(cog.tft.updatetft.callback(obj))
    bot.fetch_channel.assert_not_awaited()  # Délai de reprise encore actif.
    cog.requete_perso_bdd("UPDATE marin_sync SET retry_at=NULL")

    async def concurrent_worker(*args, **kwargs):
        await cog.tft.updatetft.callback(tracker(cog, bot))
        return SimpleNamespace(id=12)

    sender = bot.fetch_channel.return_value.send
    sender.side_effect = concurrent_worker
    asyncio.run(cog.tft.updatetft.callback(obj))
    sender.assert_awaited_once()
    assert cog.riot_get.await_count == 2 and cog.get_matchs_by_puuid.await_count == 1
    assert tft_accounts.accounts(cog.engine, 1)[0].last_match == "EUW1_9"
    with cog.engine.connect() as conn:
        state = conn.execute(text("SELECT * FROM marin_sync")).one()
        assert state.success_at and not state.error and not state.pending_since and not state.retry_at


def test_unit_write_failure_rolls_back_whole_batch(cog, linked):
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    obj = tracker(cog, bot)
    cog.riot_get = AsyncMock(side_effect=[match_data(), ranked()] * 2)
    cog.requete_perso_bdd("ALTER TABLE trackertft_mobs ADD CONSTRAINT fail_units CHECK (tier < 0)")
    with pytest.raises(IntegrityError):
        asyncio.run(obj.update_player(linked, None))
    with cog.engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM trackertft_stats")) == 1
        assert conn.scalar(text("SELECT count(*) FROM trackertft_traits")) == 0
    assert tft_accounts.accounts(cog.engine, 1)[0] == linked
    bot.fetch_channel.assert_not_awaited()
    cog.requete_perso_bdd("ALTER TABLE trackertft_mobs DROP CONSTRAINT fail_units")
    asyncio.run(obj.update_player(linked, None))
    with cog.engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM trackertft_stats")) == 2
        for table in ("trackertft_traits", "trackertft_mobs"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 1
    bot.fetch_channel.return_value.send.assert_awaited_once()


def test_manual_recap_is_read_only_and_refuses_other_participants(cog, linked):
    ctx = SimpleNamespace(guild_id=1, defer=AsyncMock(), send=AsyncMock())
    cog.riot_get = AsyncMock(side_effect=[match_data(), ranked(), match_data(puuid="lol-10")])
    asyncio.run(cog.tft.gametft.callback(None, ctx, "marin"))
    assert "embeds" not in ctx.send.await_args.kwargs
    rank = cog.current_rank(linked, ranked()[1], False)
    assert "Classement actuel" in rank["detail"] and "+20" not in rank["title"]
    asyncio.run(cog.tft.gametft.callback(None, ctx, "marin"))
    assert "indisponible" in ctx.send.await_args.args[0]
    assert tft_accounts.accounts(cog.engine, 1)[0] == linked
    with cog.engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM trackertft_stats")) == 1


def test_cached_tft_puuid_does_not_require_identity_api(cog, linked):
    cog.api_key_lol = None
    cog.riot_get = AsyncMock()
    assert asyncio.run(cog.resolve_tft_puuid(None, linked)) == "tft-10"
    cog.get_matchs_by_puuid.return_value = ["EUW1_1"]
    asyncio.run(tracker(cog, None).update_player(linked, None))
    cog.get_matchs_by_puuid.assert_awaited_once_with(None, "tft-10", count=20)
    cog.riot_get.assert_not_awaited()


@pytest.mark.parametrize("missing", [None, "", "   "])
def test_fill_missing_puuid_once_on_existing_link(cog, linked, missing):
    with cog.engine.begin() as conn:
        conn.execute(text("UPDATE trackertft SET puuid=:blank WHERE tracker_id=10"), {"blank": missing})
    cog.resolve_tft_puuid = AsyncMock(return_value="tft-10")
    cog.get_matchs_by_puuid.return_value = ["EUW1_1"]
    player, = tft_accounts.accounts(cog.engine, 1)
    asyncio.run(tracker(cog, None).update_player(player, None))
    cached, = tft_accounts.accounts(cog.engine, 1)
    assert cached == linked  # Même historique, même rang et PUUID LoL intact.
    asyncio.run(tracker(cog, None).update_player(cached, None))
    cog.resolve_tft_puuid.assert_awaited_once_with(None, player)
    cog.get_matchs_by_puuid.assert_awaited_once_with(None, "tft-10", count=20)


@pytest.mark.parametrize("failure", ["history", "rank"])
def test_cache_persists_before_first_snapshot_and_survives_restart(cog, failure):
    player, = tft_accounts.accounts(cog.engine, 2)
    cog.resolve_tft_puuid = AsyncMock(return_value="tft-11")
    cog.get_matchs_by_puuid = AsyncMock(return_value=["EUW1_6"])
    cog.get_stats_ranked = AsyncMock(return_value=ranked()[1])
    failing = cog.get_matchs_by_puuid if failure == "history" else cog.get_stats_ranked
    failing.side_effect = TimeoutError()
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    with pytest.raises(TimeoutError):
        asyncio.run(tracker(cog, bot).update_player(player, None))
    cached, = tft_accounts.accounts(cog.engine, 2)
    assert (cached.lol_puuid, cached.tft_puuid) == ("lol-11", "tft-11")
    assert cached.needs_initial_sync and cached.last_match == "0"

    failing.side_effect = None
    cog.api_key_lol = None
    asyncio.run(tracker(cog, bot).update_player(cached, None))
    initialized, = tft_accounts.accounts(cog.engine, 2)
    assert not initialized.needs_initial_sync
    assert (initialized.last_match, initialized.LP) == ("EUW1_6", 76)
    asyncio.run(tracker(cog, bot).update_player(initialized, None))
    cog.resolve_tft_puuid.assert_awaited_once_with(None, player)
    cog.get_matchs_by_puuid.assert_awaited_with(None, "tft-11", count=20)
    bot.fetch_channel.assert_not_awaited()


def full_lobby():
    match = match_data()
    info = match["info"]
    info["game_datetime"] = 1798333200123
    me = info["participants"][0]
    me["units"][0]["itemNames"] = ["TFT_Item_InfinityEdge"]
    me["augments"] = ["TFT16_Augment_TestAugment"]
    for rank in reversed(range(2, 9)):
        other = deepcopy(me)
        other.update(puuid=f"secret-{rank}", placement=rank, riotIdGameName=f"Player{rank}")
        info["participants"].append(other)
    return match


def test_full_lobby_persists_only_display_data_and_renders_after_restart(cog, linked):
    cog.riot_get = AsyncMock(side_effect=[full_lobby(), ranked()])
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    sender = bot.fetch_channel.return_value.send
    sender.side_effect = [RuntimeError(), SimpleNamespace(id=12)]
    with pytest.raises(RuntimeError):
        asyncio.run(tracker(cog, bot).update_player(linked, None))
    waiting, = tft_accounts.accounts(cog.engine, 1)
    pending = waiting.pending_recap
    assert "secret-" not in json.dumps(pending)
    rows = pending["card"]["rows"]
    assert [r["top"] for r in rows] == list(range(1, 9))
    assert rows[-1]["name"] == "Player8" and rows[0]["name"] == linked.name
    assert rows[0]["units"][0]["items"][0]["name"] == "Infinity Edge"
    assert rows[0]["augments"] == ["Test Augment"] and rows[0]["traits"][0]["count"] == 4
    asyncio.run(tracker(cog, bot).update_player(waiting, None))
    images = [call.kwargs["file"].file.getvalue() for call in sender.await_args_list]
    assert images[0] == images[1] and images[0].startswith(b"\x89PNG")
    assert cog.riot_get.await_count == 2
    history = tft_stats.history(cog.engine, linked, 16, "ALL")
    assert len(history) == 1 and history[0].played_at.timestamp() == 1798333200.123
    assert tft_stats.history(cog.engine, linked, 16, "NORMAL") == []


def test_card_fallback_and_legacy_pending(cog, monkeypatch):
    class Forbidden(Exception):
        pass

    monkeypatch.setattr(cog.interactions.errors, "Forbidden", Forbidden)
    ctx = SimpleNamespace(send=AsyncMock(side_effect=[Forbidden(), None, None]))
    asyncio.run(cog.send_card(ctx, "embed", lambda n: b"PNG", n=1))
    assert "file" in ctx.send.await_args_list[0].kwargs
    ctx.send.assert_awaited_with(embeds="embed")
    asyncio.run(cog.send_card(ctx, "old", tft_cards.recap))
    ctx.send.assert_awaited_with(embeds="old")


def test_zero_damage_not_stored_as_a_stat_and_text_fallback(cog, linked, monkeypatch):
    class Forbidden(Exception):
        pass

    monkeypatch.setattr(cog.interactions.errors, "Forbidden", Forbidden)
    game = full_lobby()
    for participant in game["info"]["participants"]:
        participant["total_damage_to_players"] = 0
    cog.riot_get = AsyncMock(side_effect=[game, ranked()])
    bot = SimpleNamespace(fetch_channel=AsyncMock())
    sender = bot.fetch_channel.return_value.send
    sender.side_effect = [Forbidden(), SimpleNamespace(id=12)]
    asyncio.run(tracker(cog, bot).update_player(linked, None))
    image, fallback = sender.await_args_list
    assert "file" in image.kwargs and "embeds" not in image.kwargs
    assert "file" not in fallback.kwargs
    embed = fallback.kwargs["embeds"]
    assert "indisponibles" in embed.fields[0].value and "+20" in embed.fields[1].name
    assert any("Infinity Edge" in f.value for f in embed.fields)
    history = tft_stats.history(cog.engine, linked, 16, "ALL")
    assert len(history) == 1 and history[0].dmg is None
    ctx = SimpleNamespace(guild_id=1, send=AsyncMock(), defer=AsyncMock())
    asyncio.run(cog.tft.tftstats.callback(None, ctx, "marin", 16, "RANKED"))
    assert ctx.send.await_args.kwargs["embeds"].fields[1].value.endswith("—")
    asyncio.run(cog.tft.tftstats.callback(None, ctx, "marin", 16))
    assert ctx.send.await_args.kwargs["embeds"].fields[1].value.endswith("90")


def test_profile_uses_tft_identity_once_and_is_optional(cog, linked):
    session = MagicMock()
    cog.riot_get = AsyncMock(side_effect=[dict(profileIconId=5870), TimeoutError()])
    for _ in range(2):
        assert asyncio.run(cog.profile_icon(session, linked, {})) == 5870
    cog.riot_get.assert_awaited_once_with(session, "tft/summoner/v1/summoners/by-puuid/tft-10", host="euw1")
    assert asyncio.run(cog.profile_icon(session, linked, {"profileIconId": 1})) == 1
    assert asyncio.run(cog.profile_icon(session, SimpleNamespace(tft_puuid="other"), {})) is None


def test_recent_placement_filters_and_command_options(cog, linked):
    ctx = SimpleNamespace(guild_id=1, defer=AsyncMock(), send=AsyncMock())
    assert [o.required for o in cog.tft.progression.options] == [True, False, False]
    asyncio.run(cog.tft.historique.callback(None, ctx, "marin"))
    assert "Aucune partie datée" in ctx.send.await_args.args[0]
    cog.requete_perso_bdd("""
        INSERT INTO trackertft_stats (joueur, match_id, top, mode, "set", played_at)
        SELECT 1, 'M' || i, 1 + (i%8), 'RANKED', 16, now() + i*interval '1 minute'
        FROM generate_series(1,21) i;
        INSERT INTO trackertft_stats (joueur, match_id, top, mode, "set", played_at)
        VALUES (1, 'M99', 3, 'NORMAL', 16, now()+interval '30 minutes'),
               (1, 'M98', 4, 'RANKED', 17, now()+interval '40 minutes');
    """)
    rows = tft_stats.history(cog.engine, linked, 16, "RANKED")
    assert [r.match_id for r in rows] == [f"M{i}" for i in range(21, 1, -1)]
    asyncio.run(cog.tft.historique.callback(None, ctx, "marin", 16, "RANKED"))
    lines = ctx.send.await_args.kwargs["embeds"].description.splitlines()
    assert len(lines) == 20 and "M21" in lines[0]
    asyncio.run(cog.tft.progression.callback(None, ctx, "marin", 16, "RANKED"))
    sent = ctx.send.await_args.kwargs
    assert sent["embeds"].description.endswith(" → ".join(str(r.top) for r in reversed(rows)))
    with Image.open(sent["file"].file) as image:
        assert image.size == (1300, 640) and image.format == "PNG"
    assert tft_cards.progression("Marin", 17, "Classé", [1]).startswith(b"\x89PNG")


def test_composition_and_records_scope_ties_and_minimum(cog, linked):
    cog.requete_perso_bdd("""
        UPDATE trackertft SET tracker_id=11 WHERE id_compte=2;
        INSERT INTO trackertft_stats (joueur,match_id,top,mode,"set",dmg)
        VALUES (1,'M1',1,'RANKED',16,100),(1,'M2',5,'RANKED',16,101),
               (2,'M2',8,'RANKED',16,999),(1,'M3',8,'RANKED',17,777);
        INSERT INTO trackertft_traits (joueur,id,name,num_units,tier_current) VALUES
            (1,'M1','TFT16_Fire',6,2),(1,'M1','TFT16_Fire',6,2),(1,'M1','TFT16_Ice',4,1),
            (1,'M1','TFT16_Extra',2,1),(1,'M2','TFT16_Ice',6,3),(1,'M2','TFT16_Fire',4,1),
            (1,'M2','TFT16_Inactive',7,0),(2,'M2','TFT16_Other',8,3);
    """)
    assert tft_stats.compositions(cog.engine, 1, 16, 3) == []
    entry, = tft_stats.compositions(cog.engine, 1, 16, 2, "RANKED")
    assert entry.traits == ["TFT16_Fire", "TFT16_Ice"]
    assert (entry.games, entry.avg_top, entry.wins, entry.top4) == (2, 3, 50, 50)
    ctx = SimpleNamespace(guild_id=1, defer=AsyncMock(), send=AsyncMock())
    for command, args in [(cog.tft.compositions, (16, "ALL", 2)), (cog.tft.tftcompo, ("marin",))]:
        asyncio.run(command.callback(None, ctx, *args))
        desc = ctx.send.await_args.kwargs["embeds"].description
        assert "Fire + Ice" in desc and "Top 1 50.0 %" in desc
    asyncio.run(cog.tft.records.callback(None, ctx, 16, "RANKED", 3))
    desc = ctx.send.await_args.kwargs["embeds"].description
    assert "101" in desc and "999" not in desc and "777" not in desc and "moyenne" not in desc
    (_, stats), = tft_stats.records(cog.engine, 1, 16, "RANKED")
    lines = list(tft_stats.record_lines([("Alice", stats), ("Bob", stats)], 2))
    assert all("Alice, Bob" in line for line in lines)
