"""Inscription LoL/TFT, paramètres par serveur et modules, sans réseau."""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import aiohttp
import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

import test_discord_commands as fixtures


ctx = fixtures.ctx
load = fixtures.load


@pytest.fixture
def registration(load, monkeypatch):
    riot = load("fonctions.match.riot_api")
    riot.api_key_lol = "clé-lol"
    riot.get_list_matchs_with_puuid = AsyncMock(return_value=[])
    riot.get_match_detail = AsyncMock(return_value={"info": {"gameId": 123}})
    mod = load("cogs.lol_account")
    mod.get_summoner_by_riot_id = AsyncMock(return_value={
        "puuid": "puuid-lol", "gameName": "Ma Rin", "tagLine": "FR",
    })
    mod.lire_bdd_perso.return_value = pd.DataFrame()
    mod.verif_module.return_value = True
    mod.resolve_season = AsyncMock(return_value=16)
    session = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(mod.aiohttp, "ClientSession", lambda: session)
    return mod, riot, session


def test_new_lol_account_can_start_without_matches(registration, ctx):
    mod, riot, session = registration
    asyncio.run(mod.LolAccount.loladd.callback(None, ctx, "Ma Rin", "#fr"))
    mod.get_summoner_by_riot_id.assert_awaited_once_with(session, "Ma Rin", "FR")
    riot.get_list_matchs_with_puuid.assert_awaited_once_with(
        session, "puuid-lol", {"start": 0, "count": 1, "api_key": "clé-lol"}, strict=True,
    )
    riot.get_match_detail.assert_not_awaited()
    session.close.assert_awaited_once()
    sql, args = mod.requete_perso_bdd.call_args.args
    assert "INSERT INTO tracker" in sql and "trackertft" not in sql
    assert args["puuid"] == "puuid-lol" and args["id"] == "0"
    assert args["riot_id"] == "marin" and args["riot_tagline"] == "FR"

    # Le premier match doit différer du point de départ, même après une panne.
    sys.modules["fonctions.gestion_bdd"].lire_bdd_perso.return_value = pd.DataFrame({"id": ["0"]}).T
    riot.get_list_matchs_with_puuid.side_effect = [TimeoutError(), [], ["EUW1_123"]]

    async def poll():
        return [await riot.getId_with_puuid("puuid-lol", session) for _ in range(3)]

    assert asyncio.run(poll()) == ["0", "0", "123"]


@pytest.mark.parametrize("error", ["quota", "timeout", "account", "duplicate"])
def test_failed_registration_never_initializes_tracker(registration, ctx, error):
    mod, riot, session = registration
    if error == "quota":
        riot.get_list_matchs_with_puuid.return_value = {"status": {"status_code": 429}}
    elif error == "timeout":
        riot.get_list_matchs_with_puuid.side_effect = asyncio.TimeoutError()
    elif error == "account":
        mod.get_summoner_by_riot_id.return_value = {"status": {"status_code": 404}}
    else:
        mod.lire_bdd_perso.side_effect = [pd.DataFrame(), pd.DataFrame({"id_compte": [4]})]
    asyncio.run(mod.LolAccount.loladd.callback(None, ctx, "Ma Rin", "FR"))
    session.close.assert_awaited_once()
    mod.requete_perso_bdd.assert_not_called()
    if error == "duplicate":
        assert "un seul serveur" in ctx.send.await_args.args[0]
    elif error == "account":
        assert "introuvable" in ctx.send.await_args.args[0]
    else:
        assert "indisponible" in ctx.send.await_args.args[0]


def test_empty_list_on_http_error_is_not_a_valid_history(load):
    riot = load("fonctions.match.riot_api")
    response = Mock(status=429, json=AsyncMock(return_value=[]))
    response.raise_for_status.side_effect = aiohttp.ClientError()
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = response
    with pytest.raises(ValueError):
        asyncio.run(riot.getId_with_puuid("puuid-lol", session, initial=True))
    response.json.assert_not_awaited()


@pytest.fixture
def db(load, monkeypatch):
    url = os.environ.get("TFT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Base PostgreSQL TFT de test non configurée")
    assert make_url(url).database == "tft_test"
    monkeypatch.setenv("API_SQL", url)
    db = load("fonctions.gestion_bdd")
    load("fonctions.lol_accounts")
    db.requete_perso_bdd("""
        CREATE TEMP TABLE tracker (
            id_compte BIGSERIAL PRIMARY KEY, server_id BIGINT, discord TEXT,
            "index" TEXT, id TEXT, puuid TEXT UNIQUE, riot_id TEXT, riot_tagline TEXT,
            id_league INT, banned BOOLEAN DEFAULT false, activation BOOLEAN DEFAULT true,
            spec_tracker BOOLEAN, challenges BOOLEAN, insights BOOLEAN, save_records BOOLEAN);
        CREATE TEMP TABLE suivi_s16 (
            "index" BIGINT PRIMARY KEY REFERENCES tracker(id_compte), wins INT, losses INT,
            "LP" INT, tier TEXT, rank TEXT, serie INT, wins_jour INT, losses_jour INT,
            "LP_jour" INT, tier_jour TEXT, rank_jour TEXT);
        CREATE TEMP TABLE ranked_aram_s16 (
            "index" BIGINT PRIMARY KEY REFERENCES tracker(id_compte), wins INT, losses INT,
            lp INT, games INT, k INT, d INT, a INT, activation BOOLEAN, rank TEXT,
            serie INT, wins_jour INT, losses_jour INT, lp_jour INT, rank_jour TEXT);
        CREATE TEMP TABLE channels_module (
            server_id BIGINT, league_ranked BOOLEAN, league_aram BOOLEAN, league_tft BOOLEAN);
        INSERT INTO channels_module VALUES (7,true,true,true),(8,true,true,true);
    """)
    yield db
    db.engine.dispose()


def test_registration_inserts_both_season_rows_with_the_lol_id(db, load, ctx, monkeypatch):
    riot = load("fonctions.match.riot_api")
    riot.get_list_matchs_with_puuid = AsyncMock(return_value=[])
    mod = load("cogs.lol_account")
    mod.verif_module.return_value = True
    mod.get_summoner_by_riot_id = AsyncMock(return_value={"puuid": "puuid-lol"})
    mod.resolve_season = AsyncMock(return_value=16)
    monkeypatch.setattr(mod.aiohttp, "ClientSession", lambda: SimpleNamespace(close=AsyncMock()))
    asyncio.run(mod.LolAccount.loladd.callback(None, ctx, "Ma Rin", "FR"))
    with db.engine.connect() as conn:
        row = conn.execute(text("""
            SELECT t.puuid, t.id, t.server_id, t.discord FROM tracker t
            JOIN suivi_s16 s ON s."index" = t.id_compte
            JOIN ranked_aram_s16 a ON a."index" = t.id_compte
        """)).one()
        assert tuple(row) == ("puuid-lol", "0", 7, "42")


def test_tracker_settings_are_guild_scoped_for_account_owner_and_admin(db, load, ctx):
    db.requete_perso_bdd("""
        INSERT INTO tracker (server_id, discord, riot_id, riot_tagline)
        VALUES (7,42,'marin','FR'),(8,99,'marin','FR'),(8,99,'marin','EUW');
        INSERT INTO ranked_aram_s16 ("index", activation) SELECT id_compte, true FROM tracker;
    """)
    mod = load("cogs.lol_account")
    mod.resolve_season = AsyncMock(return_value=16)
    mod.isOwner_slash.return_value = False
    command = mod.LolAccount.tracker_config.callback
    asyncio.run(command(None, ctx, "Ma Rin", tracker_fin=False, tracker_debut=True,
                        tracker_challenges=True, ranked_aram=False, insights=True, records=True))

    def settings():
        with db.engine.connect() as conn:
            return conn.execute(text("""
                SELECT t.activation, t.spec_tracker, t.challenges, t.insights, t.save_records, a.activation
                FROM tracker t JOIN ranked_aram_s16 a ON a."index" = t.id_compte ORDER BY t.id_compte
            """)).all()

    initial = (True, None, None, None, None, True)
    changed = (False, True, True, True, True, False)
    assert settings() == [changed, initial, initial]
    mod.isOwner_slash.return_value = True
    asyncio.run(command(None, ctx, "marin", "EUW", tracker_fin=False))
    assert "introuvable" in ctx.send.await_args.args[0]
    ctx.guild_id = 8
    asyncio.run(command(None, ctx, "marin", tracker_fin=False))
    assert "précise le tag" in ctx.send.await_args.args[0]
    mod.isOwner_slash.return_value = False
    asyncio.run(command(None, ctx, "marin", "FR", tracker_fin=False))
    assert "autorisation" in ctx.send.await_args.args[0]
    assert settings() == [changed, initial, initial]
    mod.isOwner_slash.return_value = True
    asyncio.run(command(None, ctx, "marin", "#fr", tracker_fin=False, ranked_aram=False))
    assert settings() == [changed, (False, None, None, None, None, False), initial]


def test_lol_module_updates_both_flags_and_leaves_tft_independent(db, load, ctx):
    command = load("cogs.settings").Settings.modifier_modules.callback
    for module, active, expected in (
        ("lol", False, (False, False, True)), ("tft", False, (False, False, False)),
        ("lol", True, (True, True, False)), ("tft", True, (True, True, True)),
    ):
        asyncio.run(command(None, ctx, module, active))
        with db.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT league_ranked, league_aram, league_tft FROM channels_module ORDER BY server_id
            """)).all()
            assert rows == [expected, (True, True, True)]
