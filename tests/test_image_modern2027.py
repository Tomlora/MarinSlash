"""Tests hors ligne du sélecteur, du rendu Pillow et des thèmes de modern2027."""

import asyncio
import csv
import importlib
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont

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
    stub(package + ".utils", charger_font=lambda n: ImageFont.truetype("utils/font/DejaVuSans.ttf", n),
         range_value=lambda *a, **kw: kw["couleur_fill"])
    stub(package + ".riot_api", get_image=AsyncMock(return_value=Image.new("RGBA", (40, 40))))
    stub("utils.lol", dict_rankid={}, elo_lp={}, dict_points={})
    stub("utils.emoji", emote_rank_discord={})
    stub("fonctions.api_calls", getRanks=AsyncMock())
    db = stub("fonctions.gestion_bdd", lire_bdd=Mock(return_value={}), get_data_bdd=Mock(),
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


def test_pro_catalog_and_aliases(modules):
    from scripts.build_pro_team_logos import logo_url

    logos = importlib.import_module("_test_recap_2027.pro_team_logos")
    with (ROOT / "img/pro_teams.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    catalog = logos._catalog(40)
    assert len({row["tile"] for row in rows}) == len(rows)
    for row in rows:
        assert logo_url(row["file"]).startswith(("https://media.lolpros.gg/teams/",
                                                 "https://am-a.akamaihd.net/image?"))
        badge = catalog[logos._key(row["name"])]
        assert badge.size == (40, 40)
        assert badge.getpixel((20, 20))[3] == 255
        assert badge.getpixel((0, 0))[3] == 0
        for alias in filter(None, row["aliases"].split("|")):
            assert catalog[logos._key(alias)] is badge

    m = sample()
    m.pro_teams = {0: " g2-esports ", 1: "G2", 2: "G2 NORD", 3: "G2 inconnu", 4: None,
                   5: "KC", 6: "Karmine Corp Blue", 7: pd.NA, 8: "GX", 9: "  "}
    found = logos.pro_team_logos(m, 40)
    assert set(found) == {0, 1, 2, 5, 6}
    assert found[0] is found[1] and found[0] is not found[2]
    assert found[5] is not found[6]
    for m.thisQ in ("FLEX", "NORMAL", "SWIFTPLAY", "ARAM"):
        assert not logos.pro_team_logos(m, 40)


def test_erl_division_two_2026(modules):
    logos = importlib.import_module("_test_recap_2027.pro_team_logos")
    # Noms publiés sur les différents splits, indépendants du contenu du CSV.
    lfl2 = (
        "Ancient Ones", "Caldya Esport", "Crystal Rose", "Galions Sharks", "Karmine Corp Blue Stars",
        "Lausanne Esports", "Lille Esport", "Project Conquerors", "Team High Ground", "Zephyr Esport",
    )
    prm2 = (
        "404 Multigaming e.V.", "AceGaming", "All for One Gaming", "Babos Gaming", "BvP",
        "CGN Esports", "Circus Kittens", "DKB XPERION NXT", "Esport Factory", "Hannover Esports e.V.",
        "Kanji Esports", "Locked In", "LOOKSMAXXER", "MT1 Esports", "Münster Esports", "NICE GUYS",
        "No Need Orga", "PvB", "regnum4games", "reGOLD eSport", "Reveal Multigaming", "Second Time Alive",
        "Spongecord Prime", "Team 300", "Team Rift", "The Bandits Prime", "TOG Academy", "VfB eSports",
    )
    catalog = logos._catalog(40)
    assert not [name for name in lfl2 + prm2 if logos._key(name) not in catalog]
    for clubs in [("KC", "KCB", "KCBS"), ("Galions", "Galions Sharks"), ("TOG", "TOG Academy")]:
        assert len({catalog[logos._key(name)].tobytes() for name in clubs}) == len(clubs)


def test_ranked_mixed_leagues_both_sides(modules):
    logos = importlib.import_module("_test_recap_2027.pro_team_logos")
    m = sample()
    # Le premier joueur n'a pas été reconnu par son Riot ID.
    m.pro_teams = {1: "Team Sweden", 2: "G2 Esports", 3: "Fnatic", 4: "All for One Gaming",
                   5: "Frites Esports Club", 6: "Caldya Esport", 7: "TeamOrangeGaming",
                   8: "ZYB Esport", 9: "Arctic Pandas"}
    for size in (40, 64):
        found = logos.pro_team_logos(m, size)
        assert set(found) == set(m.pro_teams)
        assert found[8] is logos._catalog(size)["zyb"]
        assert found[4] is not found[9]


def test_pro_missing_assets_are_optional(modules, monkeypatch, tmp_path):
    logos = importlib.import_module("_test_recap_2027.pro_team_logos")
    monkeypatch.setattr(logos, "IMG", tmp_path)
    m = sample()
    m.pro_teams = {2: "Solary"}
    assert not logos.pro_team_logos(m, 40)


@pytest.mark.parametrize("style", ["modern", "default", "light"])
def test_pro_logos_only_change_the_right_column(modules, style):
    selector, current, _ = modules
    m = sample()
    m.allitems = [[101, 102, 103, 104, 105, 106]] * 10
    if style == "light":
        m.get_theme = AsyncMock(return_value=theme())
    render = selector.build_modern_recap if style == "modern" else current.build_modern2027_recap
    before = asyncio.run(render(m))
    m.pro_teams = {1: "SK Gaming", 4: "Shifters", 5: "Inconnue", 9: "KCB"}
    after = asyncio.run(render(m))
    diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
    assert diff.getbbox()[0] >= 1834  # Après les six objets, même avec tous les emplacements occupés.
    for side, top in enumerate((278, 608) if style == "modern" else (326, 646)):
        assert diff.crop((1834, top, 1874, top + 44)).getbbox()
        for row in range(5):
            cy = top + 71 + row * 52
            changed = diff.crop((1834, cy - 26, 1874, cy + 26)).getbbox()
            assert bool(changed) == (side * 5 + row in (1, 4, 9))
        if not side:
            # SK blanc sur fond nuit et Shifters violet sur fond clair, y compris en surbrillance.
            assert after.getpixel((1837, top + 123))[0] < 30
            assert after.getpixel((1837, top + 279))[0] > 225

    m.pro_teams = {1: "Inconnue", 5: None}
    assert asyncio.run(render(m)).tobytes() == before.tobytes()


@pytest.mark.parametrize("style", ["modern", "default", "light"])
def test_streamers_share_the_last_column_with_teams(modules, style):
    selector, current, _ = modules
    m = sample()
    if style == "light":
        m.get_theme = AsyncMock(return_value=theme())
    render = selector.build_modern_recap if style == "modern" else current.build_modern2027_recap
    before = asyncio.run(render(m))
    m.pro_teams = {1: "Solary", 7: "Inconnue"}
    m.streamers = {1, 7}
    after = asyncio.run(render(m))
    assert ImageChops.difference(before.convert("RGB"), after.convert("RGB")).getbbox()[0] >= 1822
    for top, row, x in [(278 if style == "modern" else 326, 1, 1871),
                         (608 if style == "modern" else 646, 2, 1854)]:
        cy = top + 71 + row * 52
        pixels = set(after.convert("RGB").crop((x-14, cy-14, x+14, cy+14)).getdata())
        assert (145, 70, 255) in pixels and (255, 255, 255) in pixels
    m.thisQ = "FLEX"
    assert not importlib.import_module("_test_recap_2027.pro_team_logos").player_logos(m, 40)


@pytest.mark.parametrize("bg", [(7, 30, 57), (53, 20, 32), (17, 72, 119), (250, 250, 250),
                                (210, 235, 250), (119, 119, 119), (165, 98, 42)])
def test_profile_badges_use_row_tint_and_contrasting_text(modules, bg):
    common = importlib.import_module("_test_recap_2027.image_modern_common")
    for kind, (label, accent) in common.PROFILE_STYLES.items():
        page = Image.new("RGB", (340, 52), bg)
        draw = ImageDraw.Draw(page)
        match = SimpleNamespace(thisQ="RANKED", profile_badges={0: kind})
        assert common.draw_profile_badge(draw, match, 0, 26, bg)
        fill = page.getpixel((295, 17))
        assert fill == common.mix(bg, accent, .09)
        ink = common.readable(accent, fill, minimum=4.5)
        assert ink in set(page.crop((273, 16, 317, 37)).getdata())
        low, high = sorted(map(common._luminance, (fill, ink)))
        assert (high + .05) / (low + .05) >= 4.5
        assert page.getpixel((271, 26)) == common.mix(bg, ink, .8)
        assert page.getpixel((270, 26)) == bg
        assert draw.textlength(label, font=common._font(14)) <= 40


@pytest.mark.parametrize("style", ["modern", "default", "light"])
def test_ranked_badges_only_use_the_name_area(modules, style):
    selector, current, _ = modules
    m = sample()
    m.thisRiotIdListe = ["LongPlayerName16"] * 10
    if style == "light":
        m.get_theme = AsyncMock(return_value=theme())
    render = selector.build_modern_recap if style == "modern" else current.build_modern2027_recap
    before = asyncio.run(render(m)).convert("RGB")
    m.profile_badges = {0: "otp", 1: "first", 6: "fill", 9: "smurf"}
    after = asyncio.run(render(m)).convert("RGB")
    diff = ImageChops.difference(before, after).getbbox()
    assert diff[0] >= 101 and diff[2] <= 324
    for i in m.profile_badges:
        y = ((278, 608) if style == "modern" else (326, 646))[i // 5] + 71 + 52*(i % 5)
        assert after.getpixel((275, y)) != before.getpixel((275, y))
    m.thisQ = "FLEX"
    unmarked = asyncio.run(render(m))
    m.profile_badges = {}
    assert unmarked.tobytes() == asyncio.run(render(m)).tobytes()


@pytest.mark.parametrize("style", ["modern", "default", "light"])
def test_duo_markers_are_paired_and_stay_inside_the_portrait_area(modules, style):
    selector, current, _ = modules
    m = sample()
    if style == "light":
        m.get_theme = AsyncMock(return_value=theme())
    render = selector.build_modern_recap if style == "modern" else current.build_modern2027_recap
    m.profile_badges = {1: "first"}
    before = asyncio.run(render(m)).convert("RGB")
    m.duo_badges = {1: 1, 4: 1, 5: 2, 9: 2}
    after = asyncio.run(render(m)).convert("RGB")
    diff = ImageChops.difference(before, after)
    assert diff.getbbox()[0] >= 28 and diff.getbbox()[2] <= 62
    for start, first, last in [(278 if style == "modern" else 326, 1, 4),
                                (608 if style == "modern" else 646, 0, 4)]:
        for i in range(5):
            cy = start + 71 + 52*i
            assert bool(diff.crop((28, cy-26, 62, cy+26)).getbbox()) == (i in (first, last))


def test_legacy_pro_column_keeps_all_six_items_aligned(modules, tmp_path):
    _, _, db = modules
    legacy = importlib.import_module("_test_recap_2027.image")
    m = sample()
    m.get_theme = AsyncMock(return_value=theme())
    m.pro_teams = {1: "Solary"}
    m.streamers = {2}
    m.profile_badges = {0: "otp"}
    m.duo_badges = {0: 1, 1: 1}
    m.thisPosition, m.thisWinrateStat = "JUNGLE", 53
    m.version = {"n": dict(item="", profileicon="", champion="")}
    m.liste_ban, m.mastery_level, m.moba_ok = [], [10] * 10, False
    m.calcul_scoring = m._get_player_rank
    m.thisGold_team1 = m.thisGold_team2 = 50000
    m.ecart_top_gold = m.ecart_jgl_gold = m.ecart_mid_gold = m.ecart_adc_gold = m.ecart_supp_gold = 0
    m.thisTowerTeam = m.thisInhibTeam = m.thisDragonTeam = m.thisElderPerso = 0
    m.thisHeraldTeam = m.thisBaronTeam = m.thisHordeTeam = 0
    m.allitems = [[1, 2, 3, 4, 5, 6]] * 10
    db.lire_bdd.return_value = {42: {"wins_jour": 636, "losses_jour": 557}}
    db.lire_bdd_perso.return_value = pd.DataFrame()
    legacy.get_image.return_value = Image.new("RGBA", (65, 65), "orange")
    path = tmp_path / "legacy"
    asyncio.run(legacy.ImageGenerationMixin.resume_general(m, path, None, "+20"))
    with Image.open(path.with_suffix(".png")) as page:
        for y, step in [(445, 68), (545, 68), (1045, 80)]:
            for slot in range(6):
                assert page.getpixel((2560 + slot * step + 64, y))[:3] == (255, 165, 0)
        assert page.getpixel((3008, 445))[:3] == theme()[1]
        assert page.getpixel((3008, 545))[:3] != theme()[3]
        common = importlib.import_module("_test_recap_2027.image_modern_common")
        assert page.getpixel((645, 441))[:3] == common.mix(theme()[1], common.PALETTE.warning, .09)
        assert page.getpixel((612, 441))[:3] == page.getpixel((612, 541))[:3]
        assert (145, 70, 255) in set(page.convert("RGB").crop((2976, 613, 3040, 677)).getdata())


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
