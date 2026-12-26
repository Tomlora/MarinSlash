"""Discord simulé et lectures PostgreSQL réelles sur une base de test isolée."""
import asyncio
from datetime import datetime, timedelta, timezone
import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from fonctions import community as data
from fonctions.fantasy import database

NOW = datetime.now(timezone.utc)


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("COMMUNITY_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Base communaute_test non configurée")
    assert make_url(url).database == "communaute_test"
    engine = create_engine(url)
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    with engine.begin() as conn:
        assert not conn.scalar(text("SELECT to_regnamespace('fantasy')"))
        conn.exec_driver_sql((Path(__file__).parents[1] / "scripts/create_fantasy.sql").read_text(encoding="utf-8"))
    try:
        database.prepare_season()
        with engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TEMP TABLE tracker (id_compte int, server_id bigint, discord text, riot_id text,
                    riot_tagline text, activation boolean default true, banned boolean default false);
                CREATE TEMP TABLE channels_module(server_id bigint,activation bool,league_ranked bool,league_tft bool);
                INSERT INTO channels_module VALUES(7,true,true,true),(8,true,true,true);
                INSERT INTO tracker VALUES (1,7,'11','marin','EUW',true,false),(2,7,'12','zoe','FR',true,false),
                  (3,7,'13','zoe','EUW',true,false),(4,8,'14','else','NA',true,false),(5,7,'15','off','NA',false,false),
                  (6,7,'16','ban','NA',true,true);
                CREATE TEMP TABLE settings(parametres text,value text);
                INSERT INTO settings VALUES ('saison','17'),('set_tft','18');
                CREATE TEMP TABLE data_rank_soloq(rank text,id int);
                INSERT INTO data_rank_soloq VALUES ('GOLD I',16),('PLATINUM IV',17);
                CREATE TEMP TABLE suivi_s17("index" int,tier text,rank text,"LP" int);
                INSERT INTO suivi_s17 VALUES (1,'PLATINUM','IV',32);
                CREATE TEMP TABLE matchs(id serial, joueur int, match_id text, datetime timestamptz,
                  victoire bool, champion text, mvp int, tier text, rank text, lp int,
                  role text default 'MID', season int default 17, mode text default 'RANKED',
                  kills int default 5,deaths int default 1,assists int default 6);
                INSERT INTO matchs(joueur,match_id,datetime,victoire,champion,mvp,tier,rank,lp) VALUES
                  (1,'old',now()-interval '10 days',false,'Lux',8,'GOLD','I',94),
                  (1,'a',now()-interval '3 days',true,'Ahri',1,'PLATINUM','IV',12),
                  (1,'a',now()-interval '3 days',true,'Ahri',1,'PLATINUM','IV',12),
                  (1,'b',now()-interval '2 days',true,'Lux',2,'PLATINUM','IV',32),
                  (2,'a',now()-interval '3 days',true,'Vi',2,'GOLD','I',14),
                  (2,'b',now()-interval '2 days',false,'LeeSin',9,'GOLD','I',0);
                CREATE TEMP TABLE match_records(joueur int,match_id text,data jsonb);
                INSERT INTO match_records VALUES (1,'a','{"entries":[
                   {"category":"kills","scope":"general","place":1,"is_tie":false},
                   {"category":"kills","scope":"alltime","place":1,"is_tie":false},
                   {"category":"cs","scope":"general","place":1,"is_tie":true}]}');
                CREATE TEMP TABLE trackertft(id_compte int,tracker_id int);
                INSERT INTO trackertft VALUES(71,1),(72,2);
                CREATE TEMP TABLE suivitft("index" int,tier text,rank text,"LP" int);
                INSERT INTO suivitft VALUES(71,'GOLD','I',70);
                CREATE TEMP TABLE trackertft_stats(joueur int, match_id text,top int,played_at timestamptz,
                    mode text default 'RANKED',"set" int default 18);
                INSERT INTO trackertft_stats VALUES (71,'t1',3,now()-interval '3 days'),
                    (71,'t2',1,now()-interval '2 days'),(72,'t2',7,now()-interval '2 days'),
                    (71,'unknown',8,NULL);
                INSERT INTO trackertft_stats VALUES (71,'normal',8,now(),'NORMAL');
                INSERT INTO fantasy.league(id,guild_id,name,owner_discord_id,status,invite_digest)
                  VALUES (1,7,'Test',11,'active',NULL),(2,7,'Secret',11,'active','private');
                INSERT INTO fantasy.season(id,league_id,name,starts_at) VALUES
                  (1,1,'Printemps',now()-interval '15 days'),(2,2,'Hiver',now()-interval '15 days');
                INSERT INTO fantasy.manager(league_id,discord_user_id,draft_position)
                  VALUES(1,11,1),(1,12,2),(2,11,1),(2,12,2);
            """)
        yield engine
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP SCHEMA fantasy CASCADE")
        engine.dispose()


@pytest.fixture
def cog(monkeypatch):
    monkeypatch.setitem(sys.modules, "fonctions.gestion_bdd", NS(engine=None))
    module = importlib.import_module("cogs.community")
    yield module
    sys.modules.pop("cogs.community", None)


def test_lookup_and_scopes(db):
    assert data.suggestions(db, 7, "") == ["marin#EUW", "zoe#EUW", "zoe#FR"]
    for target in ("zoe", "off", "ban", "else", 4):
        with pytest.raises(data.CommunityError):
            data.read(db, 7, 11, (target,))
    assert data.read(db, 7, 11, ("Zo E#fr",)).players[0].owner == 12
    profile = data.read(db, 7, 11)
    assert {b.name for b in profile.boards} == {"Secret", "Test"}
    visitor = data.read(db, 7, 13, ("marin",))
    assert [b.name for b in visitor.boards] == ["Test"]
    p = profile.players[0]
    assert p.lol_rank == "Platinum IV · 32 LP"
    assert (len(p.games), p.wins, p.mvps, p.streak, p.records) == (3, 2, 1, 2, 1)
    assert profile.change(p, 7) == 38
    assert profile.change(p, 30) is None
    assert p.positions == [8, 3, 1] and p.tft_rank == "Gold I · 70 LP"
    with db.begin() as conn:
        conn.exec_driver_sql("UPDATE channels_module SET league_tft=false")
    assert not data.read(db, 7, 11).players[0].tft


def test_discord_profile_and_private_buttons(cog, db, monkeypatch):
    monkeypatch.setattr(cog, "engine", db)
    ctx = NS(guild_id=7, author=NS(id=11), send=AsyncMock(), defer=AsyncMock(), edit_origin=AsyncMock())
    asyncio.run(cog.Community.profile_command.callback(None, ctx))
    assert ctx.send.call_args.kwargs["ephemeral"]
    assert "marin#EUW" in ctx.send.call_args.kwargs["embeds"].title
    for view in cog.VIEWS:
        ctx.custom_id = f"profil:11:1:{view}"
        asyncio.run(cog.Community.switch.callback(None, ctx))
        assert len(ctx.edit_origin.call_args.kwargs["embeds"]) < 6000
    ctx.author.id = 12
    asyncio.run(cog.Community.switch.callback(None, ctx))
    assert ctx.edit_origin.await_count == len(cog.VIEWS)
    assert "propre vue" in ctx.send.call_args.args[0]


def test_empty_profile(cog):
    p = data.Player(1, 11, "marin#EUW")
    info = data.Snapshot([p], 17, 18, {}, [], NOW)
    assert info.change(p, 7) is None
    for key in cog.VIEWS:
        assert cog.profile(key, info, 11)["embeds"].to_dict()


def test_rivalry(cog, db, monkeypatch):
    from PIL import Image
    from fonctions import rivalry

    info = data.read(db, 7, 13, ("marin", "zoe#fr"))
    a, b = info.players
    together, against = rivalry.encounters(a, b)
    assert [g.match_id for g in together] == ["a"]
    assert [g.match_id for g in against] == ["b"]
    assert rivalry.series(info, a)[-1][1] == 38
    assert "marin#EUW devant 1 fois" in rivalry.compare_tft(a, b)
    assert "Secret" not in rivalry.compare_fantasy(info)
    info.boards[0].rounds.extend([(NS(closed=True), [((12, 100), (11, 150))]),
                                  (NS(closed=False), [((12, 100), (11, 0))])])
    assert "1 V / 0 N / 0 D" in rivalry.compare_fantasy(info)
    with pytest.raises(data.CommunityError):
        data.read(db, 7, 13, ("marin", "Marin#EUW"))
    monkeypatch.setattr(cog, "engine", db)
    cmd = cog.Community.rivalry_command
    assert set(cmd.autocomplete_callbacks) == {"joueur1", "joueur2"}
    ctx = NS(guild_id=7, author=NS(id=13), send=AsyncMock(), defer=AsyncMock())
    asyncio.run(cmd.callback(None, ctx, "marin", "zoe#fr"))
    assert ctx.send.call_args.kwargs["ephemeral"]
    assert "Secret" not in str(ctx.send.call_args.kwargs["embeds"].to_dict())
    with Image.open(ctx.send.call_args.kwargs["file"].file) as image:
        assert image.size == (1100, 480)
