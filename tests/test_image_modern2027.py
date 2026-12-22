"""Tests hors ligne du sélecteur, du rendu Pillow et des thèmes de modern2027."""

import asyncio
import importlib
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest
from PIL import Image, ImageFont

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def modules(monkeypatch):
    def stub(name, **kwargs):
        module = types.ModuleType(name)
        vars(module).update(kwargs)
        monkeypatch.setitem(sys.modules, name, module)
        return module

    # Charge les vrais renderers dans un package isolé, sans lancer le bot ou la BDD.
    package = "_test_recap_2027"
    stub(package, __path__=[str(ROOT / "fonctions/match")])
    stub(package + ".utils", charger_font=lambda n: ImageFont.truetype("utils/font/DejaVuSans.ttf", n))
    stub(package + ".riot_api", get_image=AsyncMock(return_value=Image.new("RGBA", (40, 40))))
    stub("utils.lol", dict_rankid={})
    db = stub("fonctions.gestion_bdd", lire_bdd=Mock(return_value={}),
              lire_bdd_perso=Mock(return_value={}), requete_perso_bdd=Mock())
    try:
        selector = importlib.import_module(package + ".image_modern")
        current = importlib.import_module(package + ".image_modern2027")
        yield selector, current, db
    finally:
        for name in list(sys.modules):
            if name.startswith(package + "."):
                del sys.modules[name]


def test_daily_stats_after_first_placement(modules):
    _, current, db = modules
    match = sample()
    match.thisTier, match.thisRank, match.thisLP = "IRON", "IV", 25
    match.thisVictory, match.thisLoose = 1, 0
    db.lire_bdd.return_value = {42: {
        "wins_jour": "0", "losses_jour": "0", "LP_jour": "0",
        "tier_jour": "Non-classe", "rank_jour": "0",
    }}
    assert current._get_daily_stats(match) == (1, 0, 25)
    db.lire_bdd.assert_called_once_with("suivi_s17", "dict")


def sample():
    # L'équipe 200 est celle du compte. Les listes du tableau placent ses alliés en tête.
    info = {
        "gameDuration": 2047,
        "teams": [
            {"teamId": 100, "objectives": {"tower": {"kills": 11}, "dragon": {"kills": 0}}},
            {"teamId": 200, "objectives": {"tower": {"kills": 9}, "dragon": {"kills": 3}}},
        ],
        "participants": [
            {"teamId": 100, "challenges": {"teamElderDragonKills": 1}},
            {"teamId": 200, "challenges": {"teamElderDragonKills": 0}},
        ],
    }
    return SimpleNamespace(
        thisQ="RANKED", id_compte=42, puuid="account", last_match="EUW1_123", session=AsyncMock(),
        match_detail=pd.DataFrame({"info": info}), thisId=6, teamId=200, nb_joueur=10,
        thisTime=34.07, thisWinBool=False, thisTeamKills=32, thisTeamKillsOp=27, thisTeamDeaths=28,
        season=17, split=1, version={}, avatar=1, riot_id="Test", thisChampName="JarvanIV",
        current_champ_list={"data": {"JarvanIV": {"name": "Jarvan IV"}}},
        thisTier="GRANDMASTER", thisRank="I", thisLP=2263, thisVictory=636, thisLoose=557,
        level_summoner=1564, player_score=5.4, _get_player_rank=lambda i: 7 if i == 1 else 1,
        thisRiotIdListe=["Joueur"] * 10, thisChampNameListe=["JarvanIV"] * 10,
        thisLevelListe=[16] * 10, thisGoldListe=[10000] * 10, thisKPListe=[56] * 10,
        thisKillsListe=[1, 3] * 5, thisDeathsListe=[0, 7] * 5, thisAssistsListe=[2, 15] * 5,
        thisKDAListe=[3, 2.57] * 5, thisMinionListe=[22] * 10, thisJungleMonsterKilledListe=[0] * 10,
        thisVisionListe=[50] * 10, thisDamageListe=[100] * 10, thisDamageRatioListe=[.2] * 10,
        thisDamageTakenListe=[300] * 10, thisDamageSelfMitigatedListe=[200] * 10,
        allitems=[[0, 101, 0, 202, 0, 0]] * 10,
    )


def theme():
    return (
        (250, 250, 250), (225, 225, 225), (0, 0, 0), (210, 235, 250),
        {n: (n, 55, 85) for n in (1, 2, 3, 8, 9, 10)},
        (60, 10, 30), (50, 10, 30), (30, 10, 30),
        (5, 50, 70), (4, 50, 70), (3, 50, 70), (1, 50, 70),
        (5, 65, 75), (80, 46, 8), (250, 240, 240), (235, 240, 230),
    )


@pytest.mark.parametrize("value,queue,expected", [
    ("legacy", "RANKED", "legacy"), ("modern", "RANKED", "modern"),
    ("MODERN2027", "RANKED", "modern2027"), ("modern2027", "FLEX", "modern2027"),
    ("modern2027", "NORMAL", "modern2027"), ("modern2027", "SWIFTPLAY", "modern2027"),
    ("modern2027", "ARAM", "legacy"), ("other", "RANKED", "legacy"), (None, "RANKED", "legacy"),
])
def test_dispatch(modules, monkeypatch, value, queue, expected):
    selector, current, db = modules
    m = sample()
    db.lire_bdd_perso.return_value = {0: {"recap_format": value}}
    saved = AsyncMock(side_effect=lambda match, image, path, embed: image)
    monkeypatch.setattr(selector, "_save_modern_recap", saved)
    monkeypatch.setattr(selector, "build_modern_recap", AsyncMock(return_value="modern"))
    monkeypatch.setattr(current, "build_modern2027_recap", AsyncMock(return_value="modern2027"))

    class Match:
        async def resume_general(self, name_img, embed, difLP):
            return "legacy"

    selector.install_modern_recap(Match)
    selector.install_modern_recap(Match)
    instance = Match()
    vars(instance).update(vars(m))
    instance.thisQ = queue
    assert asyncio.run(instance.resume_general("test", None, "+20")) == expected
    assert saved.await_count == int(expected != "legacy")
    assert db.requete_perso_bdd.call_count == (0 if expected == "legacy" else 2)
    if expected != "legacy":
        assert db.requete_perso_bdd.call_args.args[1] == {"match_id": m.last_match, "joueur": 42, "mvp": 7}
    db.lire_bdd_perso.side_effect = RuntimeError("colonne absente")
    assert asyncio.run(instance.resume_general("test", None, "+20")) == "legacy"


def test_objectives_distinguent_zero_absence_et_cote(modules):
    _, current, _ = modules
    m = sample()
    m.thisHordeTeam = 6
    pairs = current._objective_pairs(m)
    assert pairs[0] == ("9", "11")
    assert pairs[2] == ("3", "0")
    assert pairs[5] == ("6", "—")
    assert pairs[6] == ("0", "1")
    m.teamId = 100
    assert current._objective_pairs(m)[0] == ("11", "9")
    assert current._objective_pairs(m)[6] == ("1", "0")


def test_comparison(modules):
    _, current, _ = modules
    compare = current._comparison
    assert compare(2.57, 3.96, "kda") == ("2,57", "3,96", -1, False)
    assert compare(7, 4.7, "deaths") == ("7", "4,7", 1, False)
    assert compare(0, 4.7, "deaths") == ("0", "4,7", -1, True)
    assert compare(15, 12.8, "assists") == ("15", "12,8", 1, True)
    assert compare(3, 3.04, "kills")[2] == 0
    assert compare(3, None, "kills") == ("3", "—", 0, False)


def test_theme_thresholds_and_fallback(modules):
    _, current, _ = modules
    m = sample()
    colors = theme()
    m.get_theme = AsyncMock(return_value=colors)
    t = asyncio.run(current.load_theme(m))
    assert t.ranks == colors[4]
    assert [t.winrate(p, 20) for p in (60, 50, 30)] == list(colors[5:8])
    assert t.winrate(30, 9) == t.text
    assert [t.kda(k) for k in (5, 4, 3, .9)] == list(colors[8:12])
    assert (t.ally_title, t.enemy_title) == colors[14:]
    m.get_theme.return_value = ((1000, 42, 42),) + colors[1:]
    assert not asyncio.run(current.load_theme(m)).custom
    m.get_theme.side_effect = KeyError("aucun thème")
    assert not asyncio.run(current.load_theme(m)).custom


def test_modern_bleu_dark_banners_keep_bright_stats(modules):
    _, current, _ = modules
    m = sample()
    night, panel = (5, 14, 29), (9, 23, 42)
    blue, red = (49, 142, 255), (246, 72, 89)
    colors = (night, panel, (236, 242, 250), (17, 72, 119)) + theme()[4:12]
    m.get_theme = AsyncMock(return_value=colors + (blue, red, night, night))
    page = asyncio.run(current.build_modern2027_recap(m))
    for y, background, accent in [(326, (19, 58, 99), blue), (646, (86, 27, 43), red)]:
        assert page.getpixel((100, y + 7))[:3] == background
        title = page.crop((40, y + 5, 230, y + 40)).convert("RGB")
        assert accent in title.getdata()
        # Barres de participation et de dégâts de la première ligne.
        for x in (900, 1205):
            assert page.getpixel((x, y + 84))[:3] == accent
    assert page.getpixel((145, 1014))[:3] == blue
    assert page.getpixel((145, 1042))[:3] == red

    # Un autre texte de bandeau explicitement choisi reste prioritaire.
    white = (255, 255, 255)
    m.get_theme.return_value = colors + (blue, red, white, white)
    custom = asyncio.run(current.load_theme(m))
    assert custom.team_banner(True) == (blue, white)
    assert custom.team_banner(False) == (red, white)


def test_concurrent_accounts_keep_independent_colors(modules):
    _, current, _ = modules
    first, second = sample(), sample()
    second.id_compte, second.puuid = 43, "other-account"
    palette = theme()
    alternate = ((24, 16, 43), (44, 29, 70), (250, 240, 255), (85, 40, 100)) + palette[4:]
    first.get_theme = AsyncMock(return_value=palette)
    second.get_theme = AsyncMock(return_value=alternate)

    async def both():
        return await asyncio.gather(current.build_modern2027_recap(first),
                                    current.build_modern2027_recap(second))

    for image, colors in zip(asyncio.run(both()), (palette, alternate)):
        assert image.getpixel((0, 0))[:3] == colors[0]
        assert image.getpixel((1870, 444))[:3] == colors[3]


def test_render_and_save(modules, monkeypatch, tmp_path):
    selector, current, db = modules
    m = sample()
    m.get_theme = AsyncMock(return_value=theme())
    db.lire_bdd_perso.return_value = {0: dict(nb_games=103, kills=5.7, deaths=4.7, assists=12.8,
                                            winrate=46, mvp=4.2)}
    labels = []
    draw = current._draw_text

    def capture(pen, xy, text, *args, **kwargs):
        labels.append((xy, str(text)))
        draw(pen, xy, text, *args, **kwargs)

    monkeypatch.setattr(current, "_draw_text", capture)
    embed = object()
    path = tmp_path / "test"
    before = asyncio.run(selector.build_modern_recap(m, "-34"))
    assert asyncio.run(selector._render_selected_modern_recap(m, path, embed, "-34", "modern2027")) is embed
    m.session.close.assert_awaited_once()
    image = path.with_suffix(".png")
    assert image.read_bytes() == db.requete_perso_bdd.call_args.args[1]["image"]
    with Image.open(image) as result:
        assert result.size == (1920, 1080)
        for xy, idx in [((0, 0), 0), ((950, 50), 1), ((1870, 444), 3),
                        ((1810, 338), 12), ((1810, 658), 13)]:
            assert result.getpixel(xy)[:3] == theme()[idx]
    assert ((244, 128), "5.7 / 4.7 / 12.8") in labels
    assert ((765, 72), "3.94") in labels
    assert ((274, 197), "34:07") in labels
    assert ((423, 197), "28") in labels
    assert ((1189, 205), "2,57") in labels
    assert ((883, 232), "MOYENNE SUR JARVAN IV") in labels
    assert ((883, 205), "PARTIE") in labels
    after = asyncio.run(selector.build_modern_recap(m, "-34"))
    assert before.tobytes() == after.tobytes()
    m.get_theme.assert_awaited_once()

    labels.clear()
    db.lire_bdd_perso.return_value = {}
    m.thisWinBool = True
    m.get_theme.side_effect = KeyError("pas de thème")
    image = asyncio.run(current.build_modern2027_recap(m, "+20"))
    assert image.size == (1920, 1080)
    assert ((100, 197), "VICTOIRE") in labels
    assert ((1199, 232), "—") in labels
    assert ((1199, 205), "2,57") in labels
    assert image.getpixel((1870, 444))[:3] == current.RecapTheme().player


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_DSN"), reason="PostgreSQL jetable en CI")
def test_migration_preserves_formats():
    import psycopg

    sql = (ROOT / "scripts/enable_modern2027.sql").read_text(encoding="utf-8")
    with psycopg.connect(os.environ["TEST_POSTGRES_DSN"], autocommit=True) as db:
        db.execute("""CREATE TEMP TABLE tracker (
            id integer, recap_format varchar(6) DEFAULT 'legacy'
            CHECK (recap_format IN ('legacy', 'modern'))
        )""")
        db.execute("INSERT INTO tracker VALUES (1, 'modern'), (2, DEFAULT)")
        db.execute(sql)
        db.execute(sql)
        db.execute("INSERT INTO tracker VALUES (3, 'modern2027'), (4, DEFAULT)")
        assert db.execute("SELECT recap_format FROM tracker ORDER BY id").fetchall() == [
            ("modern",), ("legacy",), ("modern2027",), ("legacy",),
        ]
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("INSERT INTO tracker VALUES (5, 'invalide')")
