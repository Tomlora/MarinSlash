"""Discord simulé, PostgreSQL isolé dans une transaction annulée à chaque test."""
import asyncio
from contextlib import nullcontext
import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from fonctions import diagnostic as data
from fonctions.fantasy import database


@pytest.fixture
def cog(monkeypatch):
    monkeypatch.setitem(sys.modules, "fonctions.gestion_bdd", NS(engine=None))
    module = importlib.import_module("cogs.diagnostic")
    yield module
    sys.modules.pop("cogs.diagnostic", None)


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("DIAGNOSTIC_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Base diagnostic_test non configurée")
    assert make_url(url).database == "diagnostic_test"
    monkeypatch.setenv("API_SQL", url)
    monkeypatch.setenv("API_LOL", "secret-lol")
    monkeypatch.setenv("API_tft", "secret-tft")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            assert not conn.scalar(text("SELECT to_regnamespace('fantasy')"))
            conn.exec_driver_sql("""
                CREATE TEMP TABLE channels_module(server_id bigint, activation bool, league_ranked bool, league_tft bool);
                CREATE TEMP TABLE channels_discord(server_id bigint, chan_tracklol bigint, chan_lol_others bigint, chan_tft bigint);
                CREATE TEMP TABLE tracker(id_compte int, server_id bigint, activation bool, banned bool);
                CREATE TEMP TABLE trackertft(tracker_id int, pending_recap jsonb);
                INSERT INTO channels_module VALUES(7,true,true,true),(8,true,true,true);
                INSERT INTO channels_discord VALUES(7,70,71,72),(8,80,81,82);
                INSERT INTO tracker VALUES (1,7,true,null),(2,7,true,true),(3,7,false,false),(4,8,true,false);
            """)
            db = NS(begin=lambda: nullcontext(conn), connect=lambda: nullcontext(conn), sql=conn.exec_driver_sql)
            data.prepare(db)
            yield db
    finally:
        engine.dispose()


def context(admin):
    return NS(guild_id=7, channel_id=77, send=AsyncMock(), defer=AsyncMock(),
              author=NS(has_permission=Mock(return_value=admin)))


def channel(cog, guild=7):
    it = cog.it
    me = NS(channel_permissions=Mock(return_value=it.Permissions.ALL))
    return NS(guild=NS(id=guild, me=me), type=it.ChannelType.GUILD_TEXT, send=AsyncMock())


def test_permissions_and_database_outage(cog, monkeypatch):
    ctx = context(False)
    prepare = Mock(side_effect=OperationalError(None, None, Exception("secret")))
    monkeypatch.setattr(data, "prepare", prepare)
    for guild in (None, 7):
        ctx.guild_id = guild
        asyncio.run(cog.Diagnostic.status.callback(None, ctx, True))
        assert ctx.send.call_args.kwargs["ephemeral"]
        assert "administrateurs" in ctx.send.call_args.args[0]
    prepare.assert_not_called()
    ctx = context(True)
    asyncio.run(cog.Diagnostic.status.callback(None, ctx))
    ctx.author.has_permission.assert_called_once_with(cog.it.Permissions.ADMINISTRATOR)
    assert ctx.send.call_args.kwargs["ephemeral"]
    assert "PostgreSQL indisponible" in ctx.send.call_args.args[0]
    assert "secret" not in ctx.send.call_args.args[0]


def test_real_channel_overrides_and_ownership(cog):
    destination = channel(cog, 8)
    bot = NS(fetch_channel=AsyncMock(return_value=destination))
    assert asyncio.run(cog.inspect_channel(bot, 7, 77))[0] is None
    destination.guild.id = 7
    destination.guild.me.channel_permissions.return_value = (
        cog.it.Permissions.VIEW_CHANNEL | cog.it.Permissions.SEND_MESSAGES
    )
    assert asyncio.run(cog.inspect_channel(bot, 7, 77)) == (destination, None)
    _, problem = asyncio.run(cog.inspect_channel(bot, 7, 77, cards=True))
    assert "joindre" in problem and "intégrer" in problem


def test_quota_visible_immediately_without_triggering_an_early_alert(db):
    db.sql("""
        INSERT INTO marin_sync(guild_id,source,account_id,checked_at,error,failing_since,retry_at) VALUES
          (7,'lol',1,now(),'rate',now(),now()+interval '2 minutes'),
          (8,'lol',4,now(),'rate',now(),now()+interval '1 minute')
    """)
    report = data.read(db, 7)
    assert "Quota Riot (HTTP 429) · 1 compte · reprise possible <t:" in report.message()
    assert not report.issues
    db.sql("UPDATE marin_sync SET failing_since=now()-interval '16 minutes'")
    assert data.read(db, 7).issues == {"LoL · quota Riot atteint"}


def test_scope_and_pending_counts(db, monkeypatch):
    db.sql("""
        INSERT INTO marin_sync(guild_id,source,account_id,checked_at,error,backlog,pending_since) VALUES
          (7,'lol',1,now(),'key',20,now()-interval '16 minutes'),
          (7,'tft',1,now()-interval '21 minutes',NULL,2,now()),
          (7,'lol',2,now(),'permission',500,NULL), (7,'lol',3,now(),'permission',500,NULL),
          (8,'lol',4,now(),'permission',500,NULL), (8,'lol',1,now(),'permission',500,NULL);
        INSERT INTO trackertft VALUES(1,'{}'),(2,'{}'),(4,'{}');
    """)
    report = data.read(db, 7)
    assert dict(report.channels) == {"LoL classé": 70, "LoL autres": 71, "TFT": 72}
    assert report.issues == {"LoL · clé Riot refusée ou expirée", "LoL · au moins 20 parties à récupérer",
                             "LoL · récap bloqué depuis 15 min", "TFT · aucun contrôle depuis 20 min"}
    assert "en attente 1 dont 1 en erreur · parties à récupérer 20" in report.message()
    assert "en attente 1 dont 0 en erreur · parties à récupérer 2" in report.message()
    assert "secret" not in report.message()
    db.sql("UPDATE channels_module SET league_tft=false WHERE server_id=7")
    monkeypatch.delenv("API_tft")
    assert "TFT · suivi désactivé" in data.read(db, 7).message()
    db.sql("UPDATE channels_module SET activation=false WHERE server_id=7")
    assert not data.read(db, 7).issues


def test_durable_queue_when_sync_update_was_interrupted(db):
    from fonctions import lol_tracking

    lol_tracking.ensure_schema(db)
    db.sql("""
        ALTER TABLE tracker ADD COLUMN puuid text DEFAULT 'P', ADD COLUMN id bigint DEFAULT 42;
        INSERT INTO marin_lol_outbox(account_id,guild_id,puuid,previous_id,games,processed,payload) VALUES
            (1,7,'P','42','{A,B}',2,'{}'), (2,7,'P','42','{C}',1,'{}');
        INSERT INTO trackertft VALUES(1,'{}');
        CREATE TEMP TABLE community_weekly(guild_id bigint,channel_id bigint);
        INSERT INTO community_weekly VALUES (7,70),(8,80);
    """)
    report = data.read(db, 7)
    assert report.message().count("en attente 1 dont 0 en erreur") == 2
    assert ("Bilan hebdo", 70) in report.channels
    db.sql("UPDATE tracker SET id=43 WHERE server_id=7")
    assert data.read(db, 7).message().count("en attente 1 dont 0 en erreur") == 1


def test_fantasy_scope_and_stale_jobs(db, monkeypatch):
    monkeypatch.setattr(database, "get_engine", lambda: db)
    db.sql((Path(__file__).parents[1] / "scripts/create_fantasy.sql").read_text(encoding="utf-8"))
    assert "aucune ligue active" in data.read(db, 7).message()
    database.prepare_season()
    db.sql("""
        INSERT INTO fantasy.league(id,guild_id,name,owner_discord_id,channel_id,status)
            VALUES(1,7,'Test',11,10,'active'),(2,8,'Test',12,20,'active');
        INSERT INTO fantasy.season(id,league_id,name) VALUES(1,1,'Printemps'),(2,2,'Hiver');
        INSERT INTO fantasy.sync_job(kind,source,last_success_at,last_attempt_at,last_error,failing_since) VALUES
            ('schedule','leaguepedia-2027',null,now(),'secret',now()-interval '3 hours'),
            ('results','leaguepedia-2027',null,now()-interval '3 hours',null,null);
        INSERT INTO fantasy.notice(season_id,channel_id,event_key,body,expires_at,last_error,delivered_at,private_user) VALUES
            (1,10,'ok','secret',now()+interval '1 hour','forbidden',null,null),
            (1,10,'expired','secret',now()-interval '1 hour','secret',null,null),
            (1,10,'sent','secret',now()+interval '1 hour',null,now(),null),
            (1,10,'left','secret',now()+interval '1 hour',null,null,42),
            (1,70,'moved','secret',now()+interval '1 hour',null,null,null),
            (2,20,'other','secret',now()+interval '1 hour','secret',null,null);
    """)
    report = data.read(db, 7)
    assert "Notifications Fantasy en attente 1 dont 1 en erreur" in report.message()
    assert "secret" not in report.message()
    assert report.issues == {"Fantasy · destination inaccessible", "Leaguepedia · calendrier en erreur depuis 2 h",
                             "Fantasy · résultats sans contrôle depuis 2 h"}


def test_admin_subscription_and_retry_after_failed_alert(db, cog, monkeypatch):
    monkeypatch.setattr(cog, "engine", db)
    monkeypatch.delenv("API_LOL")
    destination = channel(cog, 8)
    app = NS(bot=NS(fetch_channel=AsyncMock(return_value=destination), get_ext=Mock()))
    ctx = context(True)
    asyncio.run(cog.Diagnostic.status.callback(app, ctx, True))
    assert not data.monitored(db)
    destination.guild.id = 7
    asyncio.run(cog.Diagnostic.status.callback(app, ctx, True))
    assert ctx.send.call_args.kwargs["ephemeral"]
    assert "Alertes dans <#77>" in ctx.send.call_args.args[0]
    assert data.monitored(db) == [7]
    destination.send.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        asyncio.run(cog.Diagnostic.notify(app, 7))
    assert not data.monitored(db)
    assert not data.read(db, 7).monitor.reported
    db.sql("UPDATE marin_monitor SET retry_at=now()-interval '1 minute'")
    destination.send.side_effect = None
    asyncio.run(cog.Diagnostic.notify(app, 7))
    sent = destination.send.call_args_list
    assert sent[0].kwargs["nonce"] == sent[1].kwargs["nonce"]
    assert sent[1].kwargs["enforce_nonce"] and "clé Riot absente" in sent[1].args[0]
    assert not data.monitored(db)
    db.sql("UPDATE marin_monitor SET retry_at=NULL")
    asyncio.run(cog.Diagnostic.notify(app, 7))
    assert destination.send.await_count == 2
    monkeypatch.setenv("API_LOL", "secret")
    asyncio.run(cog.Diagnostic.notify(app, 7))
    assert "résolus" in sent[2].args[0] and sent[2].kwargs["nonce"] != sent[1].kwargs["nonce"]
    assert not data.read(db, 7).monitor.reported
    asyncio.run(cog.Diagnostic.status.callback(app, ctx, False))
    assert not data.monitored(db)


def test_offline_worker_only_when_enabled(db, cog, monkeypatch):
    monkeypatch.setattr(cog, "engine", db)
    bot = NS(fetch_channel=AsyncMock(return_value=channel(cog)), get_ext=Mock(return_value=None))
    db.sql("UPDATE channels_module SET league_tft=false")
    report, _ = asyncio.run(cog.check(bot, 7))
    assert report.issues == {"LoL · tâche automatique arrêtée"}
    bot.get_ext.assert_called_once_with("cogs.leagueoflegends")
    bot.get_ext.return_value = NS(update=NS(running=True))
    assert not asyncio.run(cog.check(bot, 7))[0].issues


def test_no_activity_grace_and_concurrent_claim(db):
    data.configure(db, 7, 77)
    assert not data.read(db, 7).issues
    db.sql("UPDATE marin_monitor SET enabled_at=now()-interval '25 minutes'")
    report = data.read(db, 7)
    assert len(report.issues) == 2
    lease = data.reserve(db, report.monitor)
    assert lease and not data.reserve(db, report.monitor)
    data.configure(db, 7, 78)
    data.acknowledge(db, report.monitor, lease, report.issues)
    assert not data.read(db, 7).monitor.reported
    assert not data.reserve(db, report.monitor)
