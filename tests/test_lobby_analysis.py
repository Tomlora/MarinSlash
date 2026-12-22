"""Récap public, vrais champs interactions.py, sans connexion à Discord ou Riot."""
import asyncio
import importlib.util
import re
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import interactions
import pandas as pd
import pytest


@pytest.fixture
def bot(monkeypatch):
    from test_match_records_interactions import UI

    folder = Path(__file__).resolve().parents[1] / "fonctions" / "match"
    database = types.ModuleType("fonctions.gestion_bdd")
    database.lire_bdd_perso = Mock(return_value=pd.DataFrame())
    database.lire_bdd = database.requete_perso_bdd = Mock()
    monkeypatch.setitem(sys.modules, database.__name__, database)
    monkeypatch.setitem(sys.modules, "fonctions.match.records_ui", UI)
    monkeypatch.setattr(UI, "emote_champ_discord", {
        name: f"<:champ{i}:13077456439969055{i:02}>"
        for i, name in enumerate(("Poppy", "Ekko", "Ahri", "Kai'Sa", "Lulu",
                                  "Singed", "Evelynn", "Yasuo", "Ashe", "Thresh"))
    })

    def load(name):
        spec = importlib.util.spec_from_file_location(f"fonctions.match.{name}", folder / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        return module

    load("player_profiles")
    return types.SimpleNamespace(ganks=load("ganks"), fields=load("recap_fields"),
                                 detection=load("detection"), badges=load("badges"), db=database)


@pytest.fixture
def match(bot):
    game = bot.detection.DetectionMixin()
    game.thisId = 8  # ADC de l'équipe rouge, déjà passée en première position
    game.thisRiotIdListe = ["Rhinbel", "EkkoMan", "zBhBasil", "Marin", "Lili",
                            "Fradrek", "NITRO ZEUS 5000", "HyperEvelynn", "Arrow", "Hook"]
    game.thisRiotTagListe = ["EUW"] * 10
    game.thisChampNameListe = ["Poppy", "Ekko", "Ahri", "Kaisa", "Lulu",
                               "Yasuo", "Singed", "Evelynn", "Ashe", "Thresh"]
    game.thisPositionListe = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY",
                              "MID", "TOP", "JUNGLE", "ADC", "SUPPORT"]
    game.thisMinionListe = [136] * 10
    game.thisJungleMonsterKilledListe = [0] * 10
    return game


def events(bot, lanes):
    return [bot.ganks.GankEvent(120000 + i * 10000, bot.ganks.Lane(lane), False, 2)
            for i, lane in enumerate(lanes.split())]


def render(bot, match, embed=None, insights="", goals=(None, None)):
    embed = embed if embed is not None else interactions.Embed(title="Récap")
    roles = asyncio.run(match.get_lobby_analysis())
    bot.fields.add_recap_analysis(embed, goals, roles, insights)
    return "\n".join(f.value for f in embed.fields if f.name.startswith("🔍"))


def test_lobby_by_actual_role_with_shuffled_roster_and_partial_api(bot, match):
    match.thisMinionListe[6] = 206
    match.thisJungleMonsterKilledListe[6] = 8
    bot.db.lire_bdd_perso.return_value = pd.DataFrame([
        dict(compte="hyperevelynn#EUW", joueur="Nyxel", role="Jungler", team_plug="Brume Esport")
    ]).T
    match.winrate_champ_joueur = {
        "Fradrek#euw": dict(totalMatches=3),
        "hyperevelynn#EUW": dict(totalMatches=24, winrate=75),
        "zbhbasil#euw": dict(totalMatches=32, poids_games=79, winrate=59),
        "marin#euw": dict(totalMatches=1),
    }
    match.role_count = {"rhinbel": 33}
    match.role_pref = {"rhinbel": dict(main_role="support", poids_role=91)}
    match.all_role = {"rhinbel": {"top": dict(poids=9)}}
    match.dict_serie = {"zbhbasil": dict(mot="Victoire", count=6)}
    match.ally_ganks = events(bot, "top mid mid mid mid")
    match.enemy_ganks = events(bot, "mid bot top top mid mid mid bot")
    text = render(bot, match)
    assert re.findall(r"^`(\w+)`", text, re.M) == ["TOP", "JUNGLE", "MID"]
    assert "Alliés" not in text and "Adversaires" not in text
    assert "🔵 **Rhinbel** · Autofill probable · 91 % en support" in text
    assert "🔴 **NITRO ZEUS 5000** · **78 CS d’avance** (214 vs 136)" in text
    assert "🔴 **HyperEvelynn** · `PRO` **Nyxel**" in text
    assert "Jungler chez Brume Esport" in text and "**75 %** de victoires sur <:champ6:" in text
    assert ("🗺️ 🔵 Jungle alliée : appui **MID** (**4/5** tentatives)\n"
            "🗺️ 🔴 Jungle ennemie : appui **MID** (**4/8** tentatives)") in text
    assert "🔵 **zBhBasil** · **OTP** <:champ2:" in text and "6 victoires de suite" in text
    assert "↳ 79 % des parties sur <:champ2:" in text and "59 % de victoires" in text
    assert "🔴 **Fradrek** · Débute sur <:champ7:" in text and "**3 parties**" in text
    assert "Marin" not in text and "Ahri" not in text and "Yasuo" not in text
    assert "Jungler" in match.observations_proplayers and "OTP" in match.otp
    assert "hyperevelynn#euw" in bot.db.lire_bdd_perso.call_args.kwargs["params"]["accounts"]
    for line in text.splitlines():
        visible = re.sub(r"<:\w+:\d+>", "  ", line).replace("*", "").replace("`", "")
        assert len(visible) <= 48, line


def test_probable_duos_cross_check_both_accounts_and_disambiguate_names(bot, match):
    profile = sys.modules["fonctions.match.player_profiles"]
    match.thisQ, match.last_match = "RANKED", "EUW1_55"
    match.thisPuuidListe = [f"p{i}" for i in range(10)]
    match.thisRiotIdListe[0] = match.thisRiotIdListe[7]
    match.thisRiotTagListe[0] = "ALT"
    for i in (0, 3, 5, 7):
        rows = [dict(id=n, participants=[
            dict(gameName=match.thisRiotIdListe[i].upper(), tagLine=match.thisRiotTagListe[i].lower(), team="BLUE"),
            dict(gameName=match.thisRiotIdListe[i], tagLine="OTHER", team="RED"),
        ], teams=[dict(id="BLUE", result="WON"), dict(id="RED", result="LOST")])
            for n in (56, 55, 54, 53, 52, 52, 51)]
        profile.capture_history(match, i, rows, "Mobalytics")
    text = render(bot, match)
    bot.db.lire_bdd_perso.assert_called_once()
    assert match.duo_badges == {0: 1, 3: 1, 5: 2, 7: 2}
    assert "DUOS PROBABLES" in text and text.count("4 parties ensemble") == 2
    assert "HyperEvelynn#ALT + Marin" in text and "Fradrek + HyperEvelynn#EUW" in text
    match.thisQ = "FLEX"
    assert "DUOS" not in render(bot, match) and match.duo_badges == {}


def test_ugg_duos_exclude_later_games_remakes_opponents_and_ambiguous_pairs(bot, match):
    profile = sys.modules["fonctions.match.player_profiles"]
    match.thisQ, match.last_match = "RANKED", "EUW1_55"
    match.thisPuuidListe = [f"p{i}" for i in range(10)]
    def history(i, ids, **changes):
        rows = [dict(matchId=n, queueType="ranked_solo_5x5", matchDuration=1800, win=False) for n in ids]
        rows[-1].update(changes)
        profile.capture_history(match, i, rows, "U.GG")
    def duos():
        return bot.detection.probable_duos(match)
    history(0, range(56, 39, -1))
    assert list(match.player_profiles_raw["p0"]["recent_sides"]) == [str(n) for n in range(54, 44, -1)]
    history(1, [56, 55, 54, 53, 52, 52, 44])
    assert not duos()
    for changes in (dict(win=True), dict(win=None), dict(queueType="flex"), dict(matchDuration=90)):
        history(1, [55, 54, 53, 52, 51, 50], **changes)
        assert not duos()
    history(1, [54, 53, 52, 51])
    assert not duos()  # le match courant n'est pas encore dans les historiques des deux comptes
    history(1, [55, 54, 53, 52, 51])
    assert duos() == [(0, 1, 4)]
    history(2, [55, 54, 53, 52, 51])
    assert not duos()


def test_one_ranked_badge_per_row_but_all_signals_in_discord(bot, match):
    match.thisQ = "RANKED"
    match.thisPuuidListe = [f"p{i}" for i in range(10)]
    match.player_profiles_raw = {
        "p3": dict(champion=dict(games=1), current_recorded=True),
        "p8": dict(champion=dict(games=50), champion_share=77,
                   roles=dict(main="MID", games=55, counts={"MID": 55})),
    }
    text = render(bot, match)
    assert match.profile_badges == {3: "first", 8: "otp"}
    assert "1re partie" in text and "Autofill probable" in text and "**OTP**" in text
    match.thisQ = "FLEX"
    assert "1re partie" not in render(bot, match)
    assert not match.profile_badges


def test_pro_teams_follow_full_riot_id_and_scoreboard_order(bot, match):
    match.thisRiotIdListe[0] = match.thisRiotIdListe[7]
    match.thisRiotTagListe[0] = "ALT"
    bot.db.lire_bdd_perso.return_value = pd.DataFrame([
        dict(compte="hyperevelynn#EUW", joueur="Nyxel", role="Jungle", team_plug="G2 Esports"),
        dict(compte="marin#euw", joueur="Test", role="Bot", team_plug="Solary"),
    ]).T
    render(bot, match)
    bot.db.lire_bdd_perso.assert_called_once()
    assert match.pro_teams == {3: "Solary", 7: "G2 Esports"}

    bot.db.lire_bdd_perso.side_effect = RuntimeError("Base pro indisponible")
    render(bot, match)
    assert match.pro_teams == {}


def test_streamers_match_the_full_account_without_a_second_query(bot, match):
    match.thisRiotIdListe[0] = match.thisRiotIdListe[7]
    match.thisRiotTagListe[0] = "ALT"
    bot.db.lire_bdd_perso.return_value = pd.DataFrame([
        dict(compte="hyperevelynn#EUW", joueur="Nyxel", role=" streamer ", team_plug=None),
        dict(compte="marin#euw", joueur="Test", role="Streamer", team_plug="Solary"),
    ]).T
    text = render(bot, match)
    bot.db.lire_bdd_perso.assert_called_once()
    assert match.streamers == {3, 7}
    assert match.pro_teams[3] == "Solary"
    assert "`TWITCH` **Nyxel**" in text and "`PRO`" not in text
    bot.db.lire_bdd_perso.side_effect = RuntimeError()
    render(bot, match)
    assert not match.streamers


def test_no_jungle_before_analysis_then_early_attempts_only(bot, match):
    bot.db.lire_bdd_perso.side_effect = RuntimeError("Base pro indisponible")
    assert render(bot, match) == ""
    match.ally_ganks = events(bot, "mid top mid top bot mid")
    match.ally_ganks[-1].timestamp = 14 * 60 * 1000
    match.enemy_ganks = []
    text = render(bot, match)
    assert "TOP/MID** (**2/5** par lane)" in text
    assert "Jungle ennemie : aucune tentative" in text
    assert "0/0" not in text
    match.enemy_ganks = events(bot, "mid " * 10)
    line = render(bot, match).splitlines()[-1]
    assert "**MID** (**10/10** tentatives)" in line and len(line.replace("*", "")) <= 48


@pytest.mark.parametrize("sides", ["both", "ally", "none"])
def test_legacy_jungle_insight_only_keeps_sides_missing_from_lobby(bot, match, sides):
    if sides in ("both", "ally"):
        match.ally_ganks = events(bot, "top mid mid mid mid")
    if sides == "both":
        match.enemy_ganks = events(bot, "mid bot top top mid mid mid bot")
    ally = "🔵 Jungle alliée : appui **MID** (**4/5** tentatives)"
    enemy = "🔴 Jungle ennemie : appui **MID** (**4/8** tentatives)"
    other = ":green_circle: Tu as réussi **3** ganks dans les 10 premières minutes."
    legacy = f"🗺️ {ally} · {enemy}"
    embed = interactions.Embed(title="Match")
    render(bot, match, embed, f"{other}\n{legacy}")
    full_text = "\n".join(f.value for f in embed.fields)
    assert full_text.count(ally) == full_text.count(enemy) == 1
    expected = {"both": other, "ally": f"{other}\n🗺️ {enemy}", "none": f"{other}\n{legacy}"}
    assert [f.value for f in embed.fields if f.name == "Insights"] == [expected[sides]]


def test_only_duplicate_insight_leaves_no_empty_field(bot, match):
    match.enemy_ganks = events(bot, "bot bot")
    embed = interactions.Embed(title="Match")
    render(bot, match, embed, "🗺️ 🔴 Jungle ennemie : appui **BOT** (**2/2** tentatives)")
    assert [f.name for f in embed.fields] == ["🔍 Analyse lobby"]
    assert embed.fields[0].value.count("Jungle ennemie") == 1


def test_legacy_split_in_middle_of_jungle_line_preserves_other_insights(bot, match):
    match.ally_ganks = events(bot, "top top")
    roles = asyncio.run(match.get_lobby_analysis())
    embed = interactions.Embed(title="Match")
    before = ("**Vision** " + "x" * 85 + "\n") * 10
    after = "🏆 **MVP** de la partie!"
    text = before + "🗺️ 🔵 Jungle alliée : appui **TOP** (**2/2** tentatives)\n" + after
    bot.fields.add_recap_analysis(embed, (None, None), roles, text[:1000], text[1000:])
    assert embed.fields[0].value.count("Jungle alliée") == 1
    assert "\n".join(f.value for f in embed.fields if f.name.startswith("Insights")) == before + after


def test_missing_role_does_not_invent_a_duel_and_missing_icon_keeps_detection(bot, match):
    match.thisPositionListe[0] = match.thisPositionListe[6] = ""
    match.thisMinionListe[6] += 90
    match.thisChampNameListe[1] = "ChampionSansEmote"
    match.winrate_champ_joueur = {"ekkoman#EUW": dict(totalMatches=1)}
    text = render(bot, match)
    assert "CS d’avance" not in text and "AUTRE" not in text
    assert "ChampionSansEmote" not in text
    assert "Débute sur ❔ · **1 partie**" in text


def test_homonyms_thresholds_and_missing_stats(bot, match):
    match.thisRiotIdListe[8] = "Marin"
    match.thisRiotTagListe[8] = "ALT"
    match.dict_serie = {"marin": dict(mot="Défaite", count=9), "lili": dict(mot="Defaite", count=5)}
    match.winrate_joueur = {"marin#ALT": dict(winrate=40, nbgames=20),
                            "rhinbel#euw": dict(winrate=95, nbgames=19)}
    match.winrate_champ_joueur = {"fradrek#euw": "", "ekkoMan#EUW": dict(totalMatches=6),
                                  "lili#euw": dict(totalMatches=20, winrate=70, poids_games=70)}
    match.thisMinionListe[0] += 70
    text = render(bot, match)
    assert "`ADC`  <:champ3:" in text and "🔴 **Marin#ALT**" in text
    assert "**40 %** de victoires" in text and "9 défaites" not in text
    assert "5 défaites de suite" in text and "**70 %** de victoires sur" in text
    assert "OTP" not in text and "`TOP`" not in text and "`JUNGLE`" not in text
    match.thisMinionListe[0] += 1
    assert "🔵 **Rhinbel** · **71 CS d’avance**" in render(bot, match)
    match.thisPositionListe[1] = "TOP"
    assert "CS d’avance" not in render(bot, match)


def test_lobby_split_keeps_role_and_whole_player_blocks(bot):
    icon = "<:champion:1234567890123456789>"
    header = f"`MID`  {icon} vs {icon}"
    players = [f"🔵 **A**\n{icon * 20}", f"🔴 **B**\n{icon * 20}"]
    roles = [bot.fields.LobbyRole(header, players)]
    embed = interactions.Embed(title="Récap")
    bot.fields.add_recap_analysis(embed, (None, None), roles, "")
    fields = embed.to_dict()["fields"]
    assert [f["name"] for f in fields] == ["🔍 Analyse lobby", "🔍 Analyse lobby (2)"]
    assert [f["value"] for f in fields] == [header + "\n" + p for p in players]


def size(value):
    return len(value.encode("utf-16-le")) // 2


@pytest.mark.parametrize("existing", [1, 21, 24, 25])
def test_limits_with_records_goals_footer_and_insights(bot, existing):
    embed = interactions.Embed(title="Récap", description="🎖️" * 800)
    embed.set_footer(text="⚓" * 200)
    embed.set_author(name="Marin")
    for _ in range(existing):
        embed.add_field(name="Records", value="🏆" * 40, inline=False)
    jungle = "🗺️ 🔵 Jungle alliée : appui **MID** (**4/5** tentatives)"
    roles = [bot.fields.LobbyRole(f"`{role}`", ["🔵 **A** " + "🔥" * 202, "🔴 **B** " + "🔥" * 210],
                                 jungle if role == "JUNGLE" else "") for role in bot.detection.ROLE_ORDER]
    insights = "🔥" * 512 + "\n🏆 **MVP** de la partie!"
    bot.fields.add_recap_analysis(embed, ("🎯 Objectifs", "- Gagner\n- Farmer"), roles, insights)
    fields = embed.to_dict()["fields"]
    assert len(fields) <= 25
    assert all(0 < size(f["value"]) <= 1024 and size(f["name"]) <= 256 for f in fields)
    assert all(f["name"] == "Records" and f["value"] == "🏆" * 40 for f in fields[:existing])
    total = sum(size(f["name"]) + size(f["value"]) for f in fields)
    assert total + sum(size(s) for s in (embed.title, embed.description, embed.footer.text, embed.author.name)) <= 6000
    if existing < 25:
        assert jungle in "\n".join(f["value"] for f in fields)
    if existing <= 21:
        assert fields[existing]["value"] == "Gagner · Farmer"
        assert insights == "\n".join(f["value"] for f in fields if f["name"].startswith("Insights"))


def test_real_badges_keep_complete_lines_before_mvp(bot):
    match = bot.badges.BadgesMixin()
    match.last_match, match.id_compte, match.thisQ = "EUW1_123", 1, "RANKED"
    match.badges = [dict(slug="teamfight_god", type="Positive", values=[n, 30, 0]) for n in range(1, 31)]
    match._add_multikill_badges = match._add_stat_badges = Mock()
    match.get_player_performance_summary = lambda: dict(is_mvp=True, score=9)
    match.get_score_emoji = match.get_rank_text = Mock()
    match.player_score, match.player_rank = 9, 1
    asyncio.run(match.calcul_badges(False))
    embed = interactions.Embed(title="Match")
    bot.fields.add_recap_analysis(embed, (None, None), [], match.observations.strip())
    assert len(embed.fields) == 2
    expected = [f":green_circle: Gagné **{n}** sur **30** teamfights" for n in range(1, 31)]
    expected.append("🏆 **MVP** de la partie! Score: 9/10")
    assert [line for field in embed.fields for line in field.value.splitlines()] == expected


def test_titles_and_emotes_under_pressure(bot, match):
    match.ally_ganks = events(bot, "top")
    match.enemy_ganks = events(bot, "bot")
    match.winrate_joueur = {f"{name}#EUW": dict(winrate=72, nbgames=30) for name in match.thisRiotIdListe}
    match.winrate_champ_joueur = {name: dict(totalMatches=50, poids_games=75, winrate=72)
                                  for name in match.winrate_joueur}
    embed = interactions.Embed(title="Partie", description="a" * 3800)
    embed.add_field(name="Records", value="b" * 800)
    text = render(bot, match, embed, "🔥" * 160)
    assert "Jungle alliée" in text and "Jungle ennemie" in text
    assert text.count("<:") == text.count(">")
    assert all(field.value.count("**") % 2 == 0 for field in embed.fields)
    assert all(field.value.splitlines()[-1].startswith(("🔵", "🔴", "↳", "🗺️"))
               for field in embed.fields if field.name.startswith("🔍"))
    assert sum(size(f.name + f.value) for f in embed.fields) + size(embed.title + embed.description) <= 6000
