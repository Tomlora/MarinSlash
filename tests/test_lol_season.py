"""Passage de saison hors ligne et sur une base PostgreSQL de test dédiée."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from fonctions import lol_season
from fonctions.lol_lp import rank_change


RANKS = {"Non-classe 0": 0, "IRON IV": 1, "IRON III": 2, "IRON II": 3,
         "DIAMOND I": 28, "MASTER I": 29, "GRANDMASTER I": 30, "CHALLENGER I": 31}
MIGRATION = (Path(__file__).resolve().parents[1] / "scripts/update_stats_vs_champ_season.sql").read_text(
    encoding="utf-8"
)


@pytest.mark.parametrize("lp", [0, 25])
def test_placement_matches_daily_and_recap(lp):
    change = rank_change("Non-classe 0", "0", "IRON IV", str(lp), RANKS)
    assert change.lp == lp and change.placement and not change.divisions
    expected = "+25" if lp else "0"
    assert change.signed_lp == expected
    assert change.daily_label() == (f"Placement / {expected}", "➡️")


@pytest.mark.parametrize("old,old_lp,new,new_lp,delta", [
    ("IRON IV", 30, "IRON IV", 10, -20),
    ("IRON IV", 93, "IRON III", 10, 17),
    ("IRON IV", 93, "IRON II", 10, 117),
    ("IRON III", 0, "IRON IV", 75, -25),
    ("MASTER I", 480, "GRANDMASTER I", 510, 30),
    ("DIAMOND I", 90, "MASTER I", 7, 17),
    ("MASTER I", 0, "DIAMOND I", 75, -25),
    ("IRON IV", 25, " En placement", 0, 0),
])
def test_lp_changes(old, old_lp, new, new_lp, delta):
    assert rank_change(old, old_lp, new, new_lp, RANKS).lp == delta


def test_waits_for_active_tracker_before_switching(monkeypatch):
    events = []
    monkeypatch.setattr(lol_season, "advance_season", lambda *args: events.append("switch"))
    monkeypatch.setattr(lol_season, "_transition", asyncio.Lock())

    async def action():
        async with lol_season.season_activity():
            events.append("new")

    async def scenario():
        async with lol_season.season_activity():
            transition = asyncio.create_task(lol_season.switch_season(None, "s", "a", 28))
            await asyncio.sleep(0)
            job = asyncio.create_task(action())
            await asyncio.sleep(0)
            assert not events
            events.append("finished")
        await asyncio.gather(transition, job)

    asyncio.run(scenario())
    assert events == ["finished", "switch", "new"]


def test_discord_checks_global_owner_and_defers_privately(monkeypatch):
    # Même si le contrôle historique du serveur accorde l'accès au second admin.
    monkeypatch.setitem(sys.modules, "fonctions.permissions", SimpleNamespace(isOwner_slash=lambda ctx: True))
    monkeypatch.setitem(sys.modules, "fonctions.channels_discord", SimpleNamespace(mention=None))
    db = SimpleNamespace(engine=object(), get_data_bdd=None, requete_perso_bdd=None, lire_bdd_perso=None)
    monkeypatch.setitem(sys.modules, "fonctions.gestion_bdd", db)
    spec = importlib.util.spec_from_file_location("settings_test", Path(__file__).parents[1] / "cogs/settings.py")
    settings = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(settings)
    settings.switch_season = AsyncMock(return_value=17)
    owner = SimpleNamespace(bot=SimpleNamespace(app=SimpleNamespace(owner_id=42)))
    command = settings.Settings.league_nouvelle_saison
    assert command.resolved_name == "modifier_settings league_nouvelle_saison"
    assert all(option.required for option in command.options)

    def call(user, guild=1):
        ctx = SimpleNamespace(guild_id=guild, author=SimpleNamespace(id=user),
                              defer=AsyncMock(), send=AsyncMock())
        asyncio.run(command.callback(owner, ctx, "suivi_s16", "suivi_s16_2", 28))
        ctx.defer.assert_awaited_once_with(ephemeral=True)
        return ctx.send.await_args.args[0]

    assert "propriétaire" in call(7)
    assert "propriétaire" in call(42, None)
    settings.switch_season.assert_not_awaited()
    assert "S17 active" in call(42)
    settings.switch_season.assert_awaited_once_with(db.engine, "suivi_s16", "suivi_s16_2", 28)
    settings.switch_season.side_effect = lol_season.SeasonError("Archive existante")
    assert call(42) == "Archive existante"


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("LOL_SEASON_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Base PostgreSQL de test de saison non configurée")
    assert make_url(url).database == "season_test"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE settings(parametres text PRIMARY KEY, value text);
            INSERT INTO settings VALUES ('saison','16'), ('split','2'), ('season_ugg','27'),
                ('last_season','15_1'), ('season_ugg_min','22');
            CREATE TABLE suivi_s16 ("index" bigint, wins text, losses text, "LP" text,
                tier text, rank text, serie bigint, wins_jour text, losses_jour text, "LP_jour" text,
                tier_jour text, rank_jour text, classement_euw float, classement_percent_euw float);
            INSERT INTO suivi_s16 VALUES (1,'30','21','55','GOLD','III',1,'26','20','31','GOLD','IV',123,4);
            CREATE TABLE ranked_aram_s16 ("index" int PRIMARY KEY, wins bigint, losses bigint,
                lp bigint, games bigint, k bigint, d bigint, a bigint, activation boolean,
                rank text, serie int, wins_jour bigint, losses_jour bigint, lp_jour bigint, rank_jour text);
            INSERT INTO ranked_aram_s16 VALUES (1,10,5,220,15,99,21,75,false,'GOLD',2,9,4,190,'GOLD');
        """))
    monkeypatch.setitem(sys.modules, "fonctions.gestion_bdd", SimpleNamespace(engine=engine))
    try:
        yield engine
    finally:
        with engine.begin() as conn:
            conn.execute(text("""
                DROP VIEW IF EXISTS stats_vs_champ;
                DROP TABLE IF EXISTS settings, matchs, match_participant, suivi_s16, suivi_s16_2,
                    suivi_s17, ranked_aram_s16, ranked_aram_s17;
            """))
        engine.dispose()


def advance(db):
    return lol_season.advance_season(db, "suivi_s16", "suivi_s16_2", 28)


def test_rollover_and_live_defaults(db):
    assert asyncio.run(lol_season.resolve_season()) == 16
    assert advance(db) == 17
    assert asyncio.run(lol_season.resolve_season()) == 17
    assert asyncio.run(lol_season.resolve_season(0)) == 0
    assert asyncio.run(lol_season.resolve_season("16_2")) == "16_2"
    with db.connect() as conn:
        assert dict(conn.execute(text("TABLE settings")).all()) == {
            "saison": "17", "split": "1", "last_season": "16_2", "season_ugg": "28", "season_ugg_min": "22",
        }
        assert conn.execute(text("SELECT wins, tier FROM suivi_s16_2")).one() == ("30", "GOLD")
        assert conn.scalar(text("SELECT wins FROM ranked_aram_s16")) == 10
        assert conn.execute(text("TABLE suivi_s17")).one() == (
            1, "0", "0", "0", "Non-classe", "0", 0, "0", "0", "0", "Non-classe", "0", 0, 0)
        assert conn.execute(text("TABLE ranked_aram_s17")).one() == (
            1, 0, 0, 0, 0, 0, 0, 0, False, "IRON", 0, 0, 0, 0, "IRON")


@pytest.mark.parametrize("source,archive,ugg", [
    ("suivi_s15", "suivi_s16_2", 28),
    ("suivi_s16", "suivi_s16_1", 28),
    ("suivi_s16", "other_table", 28),
    ("suivi_s16", "suivi_s16_2", 27),
    ("suivi_s16", "suivi_s16_2", None),
])
def test_rejects_bad_options(db, source, archive, ugg):
    with pytest.raises(lol_season.SeasonError):
        lol_season.advance_season(db, source, archive, ugg)
    assert lol_season.current_season() == 16


@pytest.mark.parametrize("sql", [
    "CREATE TABLE suivi_s16_2 (existing int)",
    "CREATE TABLE suivi_s17 (existing int)",
    "CREATE TABLE ranked_aram_s17 (existing int)",
    "DELETE FROM settings WHERE parametres='split'",
    "DROP TABLE ranked_aram_s16",
])
def test_rejects_inconsistent_database(db, sql):
    with db.begin() as conn:
        conn.execute(text(sql))
    with pytest.raises(lol_season.SeasonError):
        advance(db)
    assert lol_season.current_season() == 16


def test_late_failure_rolls_back_tables_and_settings(db):
    with db.begin() as conn:
        conn.execute(text("ALTER TABLE settings ADD CHECK (value <> '28')"))
    with pytest.raises(IntegrityError):
        advance(db)
    assert lol_season.current_season() == 16
    with db.connect() as conn:
        assert conn.scalar(text("SELECT wins FROM suivi_s16")) == "30"
        for name in ("suivi_s16_2", "suivi_s17", "ranked_aram_s17"):
            assert conn.scalar(text("SELECT to_regclass(:name)"), {"name": name}) is None


def test_concurrent_requests_only_advance_once(db):
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(advance, db) for _ in range(2)]
    assert sum(isinstance(f.exception(), lol_season.SeasonError) for f in futures) == 1
    assert [f.result() for f in futures if not f.exception()] == [17]
    assert lol_season.current_season() == 17


def test_view_follows_settings_without_replacing_local_filters(db):
    with db.begin() as conn:
        conn.execute(text("""
            CREATE TABLE matchs(match_id text, mode text, season bigint);
            CREATE TABLE match_participant(match_id text, joueur text, team text, champion text);
            INSERT INTO matchs VALUES ('old','RANKED',16), ('new','RANKED',17), ('other','ARAM',17);
            INSERT INTO match_participant SELECT match_id, 'player', 'allie', 'A' FROM matchs;
            INSERT INTO match_participant SELECT match_id, 'opponent', 'ennemi', 'B' FROM matchs;
            INSERT INTO match_participant SELECT match_id, 'other', 'ennemi', 'C' FROM matchs;
            CREATE VIEW stats_vs_champ AS SELECT match_id, team, champion FROM match_participant mp
            WHERE match_id IN (SELECT m.match_id FROM match_participant p JOIN matchs m USING (match_id)
                WHERE p.joueur IN ('player', 'player2') AND m.mode='RANKED' AND m.season=16)
              AND team='ennemi' AND champion='B';
        """))
        for _ in range(2):
            conn.execute(text(MIGRATION))
        assert conn.execute(text("TABLE stats_vs_champ")).all() == [("old", "ennemi", "B")]
    advance(db)
    with db.connect() as conn:
        assert conn.execute(text("TABLE stats_vs_champ")).all() == [("new", "ennemi", "B")]
