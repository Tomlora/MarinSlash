"""Tests autonomes du récap de records : ni token Discord, ni base SQL, ni API Riot."""
import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pandas as pd
import pytest
from test_match_scoring import modules as scoring_modules, match_fixture, calculate


ROOT = Path(__file__).resolve().parents[1]
MATCH_DIR = ROOT / "fonctions" / "match"
COG_DIR = ROOT / "cogs"


class FakeField:
    def __init__(self, name, value, inline=False):
        self.name = name
        self.value = value
        self.inline = inline


class FakeEmbed:
    def __init__(self, title=None, description=None, color=None, **kwargs):
        self.title = title
        self.description = description
        self.color = color
        self.fields = []
        self.footer = None
        self.image = None

    def add_field(self, name, value, inline=False):
        self.fields.append(FakeField(name, value, inline))

    def set_footer(self, text):
        self.footer = text

    def set_image(self, url):
        self.image = types.SimpleNamespace(url=url)


class FakeButton:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class FakeActionRow:
    def __init__(self, *components):
        self.components = list(components)


class FakeSelect:
    def __init__(self, *options, **kwargs):
        self.options = options
        self.__dict__.update(kwargs)


def _load(source_name, path):
    spec = importlib.util.spec_from_file_location(source_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[source_name] = module
    spec.loader.exec_module(module)
    return module


def _load_under_stubs():
    original = {}
    targets = (
        "fonctions", "fonctions.match", "fonctions.match.records_display",
        "fonctions.match.records_ui", "fonctions.match.records_preferences",
        "fonctions.match.match_views", "fonctions.match.recap_details", "fonctions.match.score_explanations", "cogs.settings_records", "cogs.lol_match_views",
        "fonctions.gestion_bdd", "interactions",
        "utils", "utils.emoji", "cogs", "cogs.lol_records",
    )
    for key in targets:
        original[key] = sys.modules.get(key)

    fake_discord = types.ModuleType("interactions")
    fake_discord.Embed = FakeEmbed
    fake_discord.File = lambda file, **kwargs: types.SimpleNamespace(file=file, **kwargs)
    fake_discord.Button = FakeButton
    fake_discord.ActionRow = FakeActionRow
    fake_discord.StringSelectMenu = FakeSelect
    fake_discord.StringSelectOption = lambda **kwargs: types.SimpleNamespace(**kwargs)
    fake_discord.ButtonStyle = types.SimpleNamespace(
        PRIMARY=1, SECONDARY=2, SUCCESS=3, DANGER=4
    )
    fake_discord.OptionType = types.SimpleNamespace(STRING=3, BOOLEAN=5)
    fake_discord.Extension = type("Extension", (), {})
    fake_discord.ComponentContext = type("ComponentContext", (), {})
    fake_discord.SlashContext = type("SlashContext", (), {})
    fake_discord.SlashCommandChoice = lambda **kwargs: types.SimpleNamespace(**kwargs)
    fake_discord.SlashCommandOption = lambda **kwargs: types.SimpleNamespace(**kwargs)
    fake_discord.component_callback = lambda *args, **kwargs: lambda fn: fn
    fake_discord.slash_command = lambda *args, **kwargs: lambda fn: fn

    functions = types.ModuleType("fonctions")
    functions.__path__ = [str(ROOT / "fonctions")]
    match_pkg = types.ModuleType("fonctions.match")
    match_pkg.__path__ = [str(MATCH_DIR)]
    fake_bdd = types.ModuleType("fonctions.gestion_bdd")
    fake_bdd.lire_bdd_perso = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("La démo ne doit pas accéder à PostgreSQL.")
    )
    fake_bdd.requete_perso_bdd = fake_bdd.lire_bdd_perso

    utils = types.ModuleType("utils")
    utils.__path__ = [str(ROOT / "utils")]
    fake_emoji = types.ModuleType("utils.emoji")
    fake_emoji.emote_champ_discord = {
        "Viego": "<:Viego:123456789012345678>",
        "Ahri": "<:Ahri:234567890123456789>",
        "Kaisa": "<:Kaisa:345678901234567890>",
        "LeeSin": "<:LeeSin:456789012345678901>",
    }
    fake_emoji.emote_v2 = {}
    fake_emoji.dict_place = {1: "🥇", 2: "🥈", 3: "🥉"}

    cogs = types.ModuleType("cogs")
    cogs.__path__ = [str(COG_DIR)]

    sys.modules.update({
        "fonctions": functions,
        "fonctions.match": match_pkg,
        "fonctions.gestion_bdd": fake_bdd,
        "interactions": fake_discord,
        "utils": utils,
        "utils.emoji": fake_emoji,
        "cogs": cogs,
    })
    try:
        display = _load(
            "fonctions.match.records_display", MATCH_DIR / "records_display.py"
        )
        ui = _load("fonctions.match.records_ui", MATCH_DIR / "records_ui.py")
        cog = _load("cogs.lol_records", COG_DIR / "lol_records.py")
        preferences = sys.modules["fonctions.match.records_preferences"]
        views = _load("fonctions.match.match_views", MATCH_DIR / "match_views.py")
        details = _load("fonctions.match.recap_details", MATCH_DIR / "recap_details.py")
        view_cog = _load("cogs.lol_match_views", COG_DIR / "lol_match_views.py")
        settings = _load("cogs.settings_records", COG_DIR / "settings_records.py")
        return display, ui, cog, preferences, views, view_cog, settings, details
    finally:
        for key, value in original.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value


DISPLAY, UI, COG, PREFS, VIEWS, VIEW_COG, SETTINGS, DETAILS = _load_under_stubs()

COUNTS = {
    "none": 0,
    "alltime": 1,
    "personal": 1,
    "season": 1,
    "alltime_personal": 2,
    "all_scopes": 3,
    "tie": 2,
    "podium": 3,
    "ten": 10,
    "twenty_five": 25,
    "fifty": 50,
    "mixed": 21,
}


def test_all_demo_scenarios_have_expected_counts():
    assert set(COG.DEMO_SCENARIOS) == set(COUNTS)
    for scenario, expected in COUNTS.items():
        collector = COG.demo_collector(scenario)
        assert collector.count() == expected, scenario


def test_none_is_a_legitimate_one_page_result():
    empty = COG.demo_collector("none")
    embed = FakeEmbed()
    UI.add_featured_records(embed, empty)
    assert "Aucun record" in embed.fields[0].value
    pages = UI.build_record_pages(empty, "DEMO", demo=True)
    assert len(pages) == 1
    assert pages[0][0] == "aperçu"
    controls = COG._page_components("d", "none", 0, pages, 0)
    assert controls[0].components[0].disabled is True
    assert controls[0].components[1].disabled is True


def test_simultaneous_scopes_are_one_selected_statistic_with_separate_sections():
    c = COG.demo_collector("alltime_personal")
    assert len(UI.grouped_records(c)) == 1
    assert len(UI.featured_records(c)) == 1
    embed = FakeEmbed()
    UI.add_featured_records(embed, c)
    assert "Historique" in embed.fields[0].value
    assert "Personnel" in embed.fields[0].value
    assert len(UI.build_record_pages(c, "DEMO")) == 3


def test_previous_holder_and_champion_are_kept_in_featured_recaps():
    collector = DISPLAY.RecordsCollector()
    collector.add(DISPLAY.RecordEntry(
        scope="alltime", place=1, category="dmg", value=14000,
        old_record=12490, old_holder="JoueurHistorique",
        old_champion="Viego",
    ))
    collector.add(DISPLAY.RecordEntry(
        scope="general", place=1, category="dmg", value=14000,
        old_record=11980, old_holder="JoueurSaison",
        old_champion="Ahri",
    ))
    embed = FakeEmbed()
    UI.add_featured_records(embed, collector)
    value = embed.fields[0].value
    assert "Historique" in value
    assert "Saison" in value
    assert "12 490" in value or "12490" in value
    assert "JoueurHistorique <:Viego:123456789012345678>" in value
    assert "JoueurSaison <:Ahri:234567890123456789>" in value
    assert "(Viego)" not in value and "(Ahri)" not in value
    assert len(value) <= 1024


def test_same_previous_record_is_not_repeated_across_scopes():
    collector = DISPLAY.RecordsCollector()
    for scope in ("alltime", "general", "perso"):
        collector.add(DISPLAY.RecordEntry(
            scope=scope, place=1, category="dmg", value=14000,
            old_record=12490, old_holder="MemeJoueur",
            old_champion="Viego",
        ))
    value = UI._featured_line("dmg", UI.grouped_records(collector)["dmg"])
    assert value.count("MemeJoueur") == 1
    assert "Historique" in value and "Saison" in value and "Personnel" in value


class RecordingContext:
    def __init__(self, custom_id):
        self.custom_id = custom_id
        self.calls = []

    async def defer(self, **kwargs):
        self.calls.append(("defer", kwargs))

    def validate_components(self, kwargs):
        ids = [
            component.custom_id
            for row in kwargs.get("components", [])
            for component in row.components
        ]
        assert len(ids) == len(set(ids)), "component_custom_id_duplicated"

    async def send(self, content=None, **kwargs):
        self.validate_components(kwargs)
        self.calls.append(("send", content, kwargs))

    async def edit_origin(self, **kwargs):
        self.validate_components(kwargs)
        self.calls.append(("edit_origin", kwargs))


def test_real_open_always_finishes_its_deferred_response():
    old_load = COG.load_record_snapshot
    old_build = COG.build_record_pages
    try:
        COG.load_record_snapshot = lambda *_: COG.demo_collector("all_scopes")
        cog = COG.LolRecords.__new__(COG.LolRecords)
        ctx = RecordingContext("lolrec_open_EUW1_7996537266_5")
        asyncio.run(cog.on_real_open(ctx))
        assert ctx.calls[0] == ("defer", {"ephemeral": True})
        assert ctx.calls[-1][0] == "send"
        assert ctx.calls[-1][2]["ephemeral"] is True
        assert "embeds" in ctx.calls[-1][2]

        def raises(*args, **kwargs):
            raise RuntimeError("Erreur de construction du paginator")

        COG.build_record_pages = raises
        failed_ctx = RecordingContext("lolrec_open_EUW1_7996537266_5")
        asyncio.run(cog.on_real_open(failed_ctx))
        assert failed_ctx.calls[0][0] == "defer"
        assert failed_ctx.calls[-1][0] == "send"
        assert "Impossible" in failed_ctx.calls[-1][1]
    finally:
        COG.load_record_snapshot = old_load
        COG.build_record_pages = old_build


def test_slow_database_returns_terminal_message_not_infinite_spinner():
    import time

    old_load = COG.load_record_snapshot
    old_timeout = COG.RECORD_LOAD_TIMEOUT_SECONDS
    try:
        COG.load_record_snapshot = lambda *_: time.sleep(0.04)
        COG.RECORD_LOAD_TIMEOUT_SECONDS = 0.001
        ctx = RecordingContext("lolrec_open_EUW1_7996537266_5")
        cog = COG.LolRecords.__new__(COG.LolRecords)
        asyncio.run(cog.on_real_open(ctx))
        assert ctx.calls[0][0] == "defer"
        assert ctx.calls[-1][0] == "send"
        assert "trop de temps" in ctx.calls[-1][1]
    finally:
        COG.load_record_snapshot = old_load
        COG.RECORD_LOAD_TIMEOUT_SECONDS = old_timeout


def test_navigation_defers_edit_and_acknowledges_database_errors():
    old_load = COG.load_record_snapshot
    try:
        COG.load_record_snapshot = lambda *_: COG.demo_collector("ten")
        cog = COG.LolRecords.__new__(COG.LolRecords)
        ctx = RecordingContext("lolrec_page_r_EUW1_7996537266_5_1")
        asyncio.run(cog.on_page(ctx))
        assert ctx.calls[0] == ("defer", {"edit_origin": True})
        assert ctx.calls[-1][0] == "edit_origin"
        assert "embeds" in ctx.calls[-1][1]

        def raises(*args, **kwargs):
            raise RuntimeError("DB indisponible")

        COG.load_record_snapshot = raises
        failed_ctx = RecordingContext("lolrec_page_r_EUW1_7996537266_5_1")
        asyncio.run(cog.on_page(failed_ctx))
        assert failed_ctx.calls[0][0] == "defer"
        assert failed_ctx.calls[-1][0] == "edit_origin"
        assert "Impossible" in failed_ctx.calls[-1][1]["content"]
    finally:
        COG.load_record_snapshot = old_load


def test_all_scopes_preserved_in_detail():
    c = COG.demo_collector("all_scopes")
    pages = UI.build_record_pages(c, "DEMO", demo=True)
    assert [scope for scope, _ in pages] == [
        "aperçu", "alltime", "general", "perso"
    ]


def test_ties_and_podiums_are_labeled_differently():
    tie = UI.build_record_pages(COG.demo_collector("tie"), "DEMO")
    podium = UI.build_record_pages(COG.demo_collector("podium"), "DEMO")
    assert any(
        "Égalisation" in field.value
        for _, page in tie[1:]
        for field in page.fields
    )
    assert any(
        "Top " in field.value
        for _, page in podium[1:]
        for field in page.fields
    )


def test_long_pages_fit_all_discord_embed_limits_and_never_drop_entries():
    for scenario in ("ten", "twenty_five", "fifty", "mixed"):
        collector = COG.demo_collector(scenario)
        pages = UI.build_record_pages(collector, "EUW1_1234567890", demo=True)
        assert len(pages) > 1
        assert sum(len(embed.fields) for _, embed in pages[1:]) == collector.count()
        assert len({field.name for _, page in pages[1:] for field in page.fields}) > 5
        for _, embed in pages:
            assert len(embed.title) <= 256
            assert len(embed.description) <= 4096
            assert len(embed.fields) <= 5
            assert len(embed.footer) <= 2048
            assert all(len(field.name) <= 256 for field in embed.fields)
            assert all(len(field.value) <= 1024 for field in embed.fields)
            text_length = len(embed.title) + len(embed.description) + len(embed.footer)
            text_length += sum(len(f.name) + len(f.value) for f in embed.fields)
            assert text_length <= 6000, scenario


def test_pagination_navigation_reaches_last_page():
    collector = COG.demo_collector("fifty")
    pages = UI.build_record_pages(collector, "DEMO")
    assert len(pages) == 13
    first = COG._page_components("d", "fifty", 0, pages, 0)
    last = COG._page_components("d", "fifty", 0, pages, len(pages) - 1)
    assert first[0].components[0].disabled
    assert not first[0].components[1].disabled
    assert not last[0].components[0].disabled
    assert last[0].components[1].disabled
    assert len(first) <= 5
    assert all(len(row.components) <= 5 for row in first)


def test_button_and_match_ids_remain_under_custom_id_limit():
    button = UI.make_open_button("EUW1_1234567890", 123456789)
    assert COG.OPEN_RE.fullmatch(button.custom_id)
    assert len(button.custom_id) <= 100
    assert COG._normalize_match_id("1234567890") == "EUW1_1234567890"
    assert COG._normalize_match_id("euw1-1234567890") == "EUW1_1234567890"
    controls = COG._page_components(
        "r", "EUW1_1234567890", 123456789,
        UI.build_record_pages(COG.demo_collector("ten"), "DEMO"), 0,
    )
    assert all(
        len(component.custom_id) <= 100
        for row in controls for component in row.components
    )


def test_demo_selector_includes_every_case():
    controls = COG._demo_components("none")
    assert len(controls) == 2
    options = controls[0].components[0].options
    assert {option.value for option in options} == set(COUNTS)
    assert len(options) <= 25


def test_snapshot_roundtrip_keeps_both_distinctions_and_no_records():
    old_write = UI.requete_perso_bdd
    old_read = UI.lire_bdd_perso
    old_schema = UI.SCHEMA_READY
    try:
        UI.SCHEMA_READY = True
        captured = {}

        def write(sql, params):
            captured["payload"] = params["data"]
            captured["sql"] = sql

        UI.requete_perso_bdd = write
        UI.lire_bdd_perso = lambda *args, **kwargs: pd.DataFrame(
            [{"data": json.loads(captured["payload"])}]
        ).T

        original = COG.demo_collector("alltime_personal")
        assert UI.save_record_snapshot("EUW1_1234567890", 3, original)
        assert "ON CONFLICT" in captured["sql"]
        restored = UI.load_record_snapshot("EUW1_1234567890", 3)
        assert restored.count() == 2
        assert {entry.scope for scope in restored.records
                for entry in restored.records[scope]} == {"alltime", "perso"}

        assert UI.save_record_snapshot("EUW1_1234567890", 3, COG.demo_collector("none"))
        assert UI.load_record_snapshot("EUW1_1234567890", 3).is_empty()
    finally:
        UI.requete_perso_bdd = old_write
        UI.lire_bdd_perso = old_read
        UI.SCHEMA_READY = old_schema


def test_demo_scoreboard_is_generated_offline():
    from PIL import Image

    path = COG._demo_image()
    try:
        with Image.open(path) as image:
            assert image.size == (1140, 430)
            assert image.format == "PNG"
    finally:
        os.unlink(path)


def test_every_paginator_message_has_unique_ids_and_valid_targets():
    for scenario in COG.DEMO_SCENARIOS:
        pages = UI.build_record_pages(COG.demo_collector(scenario), "EUW1_1234567890")
        for kind, key in (("d", scenario), ("r", "EUW1_1234567890")):
            for index in range(len(pages)):
                rows = COG._page_components(kind, key, 123456789, pages, index)
                buttons = [button for row in rows for button in row.components]
                ids = [button.custom_id for button in buttons]
                assert len(ids) == len(set(ids)), (scenario, kind, index, ids)
                for button in buttons:
                    assert len(button.custom_id) <= 100
                    if button.custom_id == "lolrec_close":
                        continue
                    match = COG.PAGE_RE.fullmatch(button.custom_id)
                    assert match is not None, button.custom_id
                    parsed_kind, parsed_key, player, target = match.groups()
                    assert (parsed_kind, parsed_key, player) == (kind, key, "123456789")
                    assert 0 <= int(target) < len(pages)


def test_compact_record_line_keeps_score_holder_and_champion_together():
    entry = DISPLAY.RecordEntry(
        scope="general", place=5, category="tf_damage_window", value=13401,
        old_record=13290, old_holder="<@123456789012345678>", old_champion="Ahri",
    )
    line = UI._featured_line(entry.category, [entry])
    first_line = line.splitlines()[0]
    assert "**dmg max en teamfight** → `13401`" in first_line
    assert "~~13290~~ <@123456789012345678> <:Ahri:234567890123456789>" in first_line
    assert "(Ahri)" not in line
    _, detail = UI._detail_field(entry)
    assert "→ `13401` ・ ~~13290~~" in detail
    assert "<:Ahri:234567890123456789>" in detail
    assert "Top 5" in detail
    entry.is_tie = True
    entry.old_record = entry.value
    assert "Égalise" in UI._featured_line(entry.category, [entry])
    assert "~~" not in UI._detail_field(entry)[1]


def test_champion_icons_tolerate_riot_spelling_and_missing_icons():
    for name, key in (("aHrI", "Ahri"), ("Kai'Sa", "Kaisa"), ("Lee Sin", "LeeSin")):
        assert UI._champion_icon(name) == UI.emote_champ_discord[key]
    assert UI._champion_icon(None) == ""
    assert UI._champion_icon("Unknown champion") == ""


def test_new_controls_and_legacy_buttons_reach_the_expected_page():
    cog = COG.LolRecords.__new__(COG.LolRecords)
    for scenario in COG.DEMO_SCENARIOS:
        pages = UI.build_record_pages(COG.demo_collector(scenario), "EUW1_1234567890")
        ctx = RecordingContext(f"lolrec_demo_open_{scenario}")
        asyncio.run(cog.on_demo_open(ctx))
        assert ctx.calls[0] == ("defer", {"ephemeral": True})
        assert "embeds" in ctx.calls[-1][2]
        for index in range(len(pages)):
            for row in COG._page_components("d", scenario, 0, pages, index):
                for button in row.components:
                    if getattr(button, "disabled", False):
                        continue
                    if button.custom_id == "lolrec_close":
                        continue
                    match = COG.PAGE_RE.fullmatch(button.custom_id)
                    target = int(match.group(4))
                    ctx = RecordingContext(button.custom_id)
                    asyncio.run(cog.on_page(ctx))
                    assert ctx.calls[0] == ("defer", {"edit_origin": True})
                    assert ctx.calls[-1][0] == "edit_origin"
                    assert ctx.calls[-1][1]["embeds"].footer.startswith(
                        f"Page {target + 1}/{len(pages)}"
                    )
    ctx = RecordingContext("lolrec_page_d_all_scopes_0_2")
    asyncio.run(cog.on_page(ctx))
    assert ctx.calls[-1][1]["embeds"].footer.startswith("Page 3/4")


def test_public_recap_uses_old_scope_sections_and_complete_record_lines():
    collector = DISPLAY.RecordsCollector()
    for scope, place, category, score, old, champion in (
        ("alltime", 5, "tf_physical_damage_window", 12536, 12490, "Ahri"),
        ("alltime", 8, "tf_damage_window", 13401, 13364, "Viego"),
        ("general", 5, "tf_physical_damage_window", 12536, 12490, "Ahri"),
        ("general", 5, "tf_damage_window", 13401, 13290, "Ahri"),
    ):
        collector.add(DISPLAY.RecordEntry(
            scope, place, category, score, old, "<@123456789012345678>", champion
        ))
    embed = FakeEmbed()
    UI.add_featured_records(embed, collector, preferences=PREFS.RecordPreferences(layout='sections'))
    field = embed.fields[0]
    assert field.name == "Exploits"
    alltime, season, footer = field.value.split("\n\n")
    assert alltime.splitlines()[0] == DISPLAY.SCOPE_CONFIG["alltime"]["header"]
    assert season.splitlines()[0] == DISPLAY.SCOPE_CONFIG["general"]["header"]
    assert len(alltime.splitlines()) == len(season.splitlines()) == 3
    assert "→ `12536` ・ ~~12490~~" in alltime
    assert "→ `12536` ・ ~~12490~~" in season
    assert "#8 **dmg max en teamfight** → `13401` ・ ~~13364~~" in alltime
    assert "#5 **dmg max en teamfight** → `13401` ・ ~~13290~~" in season
    for line in alltime.splitlines()[1:] + season.splitlines()[1:]:
        assert "<@123456789012345678> <:" in line
    assert footer == "4 distinctions · 2 statistiques"
    assert "↳" not in field.value
    assert "Records Perso" not in field.value


def test_public_recap_limits_statistics_without_cutting_their_scopes():
    import re

    collectors = [COG.demo_collector(scenario) for scenario in COG.DEMO_SCENARIOS]
    long = DISPLAY.RecordsCollector()
    for category in (
        "tf_dead_damage_share_pct", "tf_damage_window_share_pct", "vision_score", "gold_min"
    ):
        for scope in UI.SCOPES:
            long.add(DISPLAY.RecordEntry(
                scope, 1, category, 99, 88, "Détenteur" * 30, "Viego",
            ))
    collectors.append(long)
    for collector in collectors:
        embed = FakeEmbed()
        UI.add_featured_records(embed, collector, preferences=PREFS.RecordPreferences(layout='sections'))
        text = embed.fields[0].value
        assert len(text) <= 960
        shown = set(re.findall(r"\*\*([^*]+)\*\* →", text))
        assert len(shown) <= 3
        if collector.is_empty():
            continue
        assert shown
        for scope in UI.SCOPES:
            expected = [
                entry for entry in collector.records.get(scope, [])
                if UI.display_label(entry.category) in shown
            ]
            sections = [
                section for section in text.split("\n\n")
                if section.startswith(DISPLAY.SCOPE_CONFIG[scope]["header"])
            ]
            if not expected:
                assert not sections
                continue
            assert len(sections) == 1
            assert len(sections[0].splitlines()) - 1 == len(expected)
            for entry in expected:
                assert f"**{UI.display_label(entry.category)}** →" in sections[0]
        hidden = len(UI.grouped_records(collector)) - len(shown)
        if hidden:
            assert f"**+{hidden} autre(s) statistique(s)**" in text
        # Le détail reste exhaustif, même si le récap atteint son budget.
        pages = UI.build_record_pages(collector, "EUW1_1234567890")
        assert sum(len(page.fields) for _, page in pages[1:]) == collector.count()


def test_preferences_default_and_all_scope_combinations_in_both_layouts():
    from itertools import product

    assert PREFS.RecordPreferences().layout == "compact"
    original = COG.demo_collector("all_scopes")
    for layout in PREFS.LAYOUTS:
        for enabled in product((False, True), repeat=3):
            scopes = tuple(s for s, show in zip(UI.SCOPES, enabled) if show)
            prefs = PREFS.RecordPreferences(layout, scopes)
            filtered = PREFS.filter_records(original, prefs)
            assert filtered.count() == len(scopes)
            assert original.count() == 3
            embed = FakeEmbed()
            UI.add_featured_records(embed, original, preferences=prefs)
            pages = UI.build_record_pages(original, "EUW1_1", preferences=prefs)
            assert [scope for scope, _ in pages[1:]] == list(scopes)
            if not scopes:
                assert not embed.fields
                assert "/settings_records" in pages[0][1].fields[0].value
            else:
                assert len(embed.fields[0].value) <= 960
                if layout == "compact":
                    assert "↳" in embed.fields[0].value
                else:
                    assert "↳" not in embed.fields[0].value


def test_settings_update_only_the_calling_discord_user_and_preserve_false():
    old_save, old_load = SETTINGS.save_preferences, SETTINGS.load_preferences
    calls = []
    try:
        SETTINGS.save_preferences = lambda *args: calls.append(args)
        SETTINGS.load_preferences = lambda *args, **kwargs: PREFS.RecordPreferences("sections", ())
        cog = SETTINGS.SettingsRecords.__new__(SETTINGS.SettingsRecords)
        ctx = RecordingContext("")
        ctx.author = types.SimpleNamespace(id=123)
        asyncio.run(cog.settings_records(ctx, format="sections", alltime=False, saison=False, perso=False))
        assert calls == [(123, "sections", False, False, False)]
        assert ctx.calls[0] == ("defer", {"ephemeral": True})
        assert ctx.calls[-1][2]["ephemeral"]
        assert "Aucune" in ctx.calls[-1][2]["embeds"].fields[1].value
        calls.clear()
        asyncio.run(cog.settings_records(ctx))
        assert not calls
    finally:
        SETTINGS.save_preferences, SETTINGS.load_preferences = old_save, old_load


def test_settings_database_failure_is_reported_without_success_message():
    old = SETTINGS.save_preferences
    try:
        def fails(*args):
            raise RuntimeError("DB unavailable")
        SETTINGS.save_preferences = fails
        ctx = RecordingContext("")
        ctx.author = types.SimpleNamespace(id=123)
        cog = SETTINGS.SettingsRecords.__new__(SETTINGS.SettingsRecords)
        asyncio.run(cog.settings_records(ctx, perso=False))
        assert "Impossible" in ctx.calls[-1][1]
        assert "embeds" not in ctx.calls[-1][2]
    finally:
        SETTINGS.save_preferences = old


def test_preference_storage_uses_bound_parameters_and_rejects_invalid_layout():
    old = PREFS.requete_perso_bdd
    calls = []
    try:
        PREFS.requete_perso_bdd = lambda *args: calls.append(args)
        PREFS.save_preferences(123, perso=False)
        assert calls[-1][1] == {"discord": 123, "layout": None, "alltime": None, "saison": None, "perso": False}
        assert "ON CONFLICT" in calls[-1][0]
        calls.clear()
        try:
            PREFS.save_preferences(123, layout="invalid")
            assert False
        except ValueError:
            pass
        assert not calls
    finally:
        PREFS.requete_perso_bdd = old


def test_private_record_buttons_use_viewer_preferences_on_every_page():
    old_load, old_prefs = COG.load_record_snapshot, COG.load_preferences
    collector = COG.demo_collector("all_scopes")
    users = []
    try:
        COG.load_record_snapshot = lambda *args: collector
        def prefs(discord):
            users.append(discord)
            return PREFS.RecordPreferences("compact", ("perso",))
        COG.load_preferences = prefs
        cog = COG.LolRecords.__new__(COG.LolRecords)
        ctx = RecordingContext("lolrec_open_EUW1_123_5")
        ctx.author = types.SimpleNamespace(id=456)
        asyncio.run(cog.on_real_open(ctx))
        rows = ctx.calls[-1][2]["components"]
        assert [b.label for b in rows[1].components] == ["Aperçu", "Personnel"]
        page = RecordingContext("lolrec_page_r_EUW1_123_5_1_next")
        page.author = ctx.author
        asyncio.run(cog.on_page(page))
        assert "Personnel" in page.calls[-1][1]["embeds"].title
        assert users == [456, 456]
        assert collector.count() == 3
    finally:
        COG.load_record_snapshot, COG.load_preferences = old_load, old_prefs


def example_match():
    return {"match_id": "EUW1_123", "joueur": 5, "player_name": "Marin#TEST",
            "mode": "RANKED", "date": 2000, "champion": "Ahri", "role": "MID",
            "victoire": True, "time": 32.05, "kills": 12, "deaths": 3, "assists": 9,
            "dmg_min": 900, "cs_min": 8, "gold_min": 450, "vision_score": 30,
            "kp": 70, "kda": 7, "vision_min": 0.9}


def test_analysis_and_progression_pages_are_bounded_and_keep_all_fights():
    match = example_match()
    fights = [{"start_ms": i * 60000, "end_ms": i * 60000 + 45000,
               "damage_window_estimated": 1000 + i, "fight_kills": 2,
               "fight_deaths": 0, "fight_assists": 3, "allied_kills": 4, "enemy_kills": 1}
              for i in range(17)]
    analysis = VIEWS.build_analysis_pages(match, fights)
    chronology = [p for p in analysis if "Chronologie" in p.title]
    assert sum(len(p.fields) for p in chronology) == 17
    assert "32:05" in analysis[0].fields[0].value
    history = [{**match, "match_id": f"EUW1_{i}", "date": i, "dmg_min": 800} for i in range(10)]
    progression = VIEWS.build_progress_pages(match, history)
    for page in analysis + progression:
        assert len(page.fields) <= 5
        assert all(len(f.value) <= 1024 for f in page.fields)
        assert sum(len(f.name) + len(f.value) for f in page.fields) + len(page.description) + len(page.title) + len(page.footer) <= 6000
    history_pages = [p for p in progression if "référence" in p.title]
    assert sum(len(p.fields) for p in history_pages) == 10
    assert "+100" in VIEWS.comparison(match, history, "dmg_min")
    assert "+12.5" in VIEWS.comparison(match, history, "dmg_min")


def test_progression_handles_null_zero_and_short_history_without_invented_values():
    match = example_match()
    assert "Aucune valeur antérieure" in VIEWS.comparison(match, [], "dmg_min")
    assert "non enregistrée" in VIEWS.comparison({}, [{"dmg_min": 10}], "dmg_min")
    assert "nan" not in VIEWS.comparison(match, [{"dmg_min": float("nan")}], "dmg_min")
    zero = VIEWS.comparison(match, [{"dmg_min": 0}], "dmg_min")
    assert "+900" in zero and "%" not in zero
    pages = VIEWS.build_progress_pages(match, [])
    assert "Échantillon limité" in pages[0].fields[0].value
    assert VIEWS.clock_ms(658000) == "10:58"


def test_match_buttons_and_navigation_have_unique_valid_ids():
    for button in (None, UI.make_open_button("EUW1_123", 5)):
        rows = VIEWS.make_match_buttons("EUW1_123", 5, button)
        assert [len(row.components) for row in rows] == ([5, 1] if button is None else [5, 2])
        for component in [c for row in rows for c in row.components if c.custom_id.startswith("lolview_open_")]:
            assert VIEW_COG.OPEN_RE.fullmatch(component.custom_id) or component.custom_id == "lolview_open_map_EUW1_123_5"
    for kind in ("teamfight", "ganks", "score", "analysis", "progress"):
        for total in (1, 2, 13):
            for index in range(total):
                rows = VIEW_COG.page_components(kind, "EUW1_123", 5, index, total)
                buttons = rows[0].components
                ids = [b.custom_id for b in buttons]
                assert len(ids) == len(set(ids))
                assert all(len(i) <= 100 for i in ids)
                assert int(VIEW_COG.PAGE_RE.fullmatch(ids[0]).group(4)) == max(0, index - 1)
                assert int(VIEW_COG.PAGE_RE.fullmatch(ids[1]).group(4)) == min(total - 1, index + 1)


def test_encounters_open_privately_and_edit_only_the_same_response(monkeypatch):
    rows = [dict(name="Nova#EUW", ally_wins=2, ally_losses=0, enemy_wins=1, enemy_losses=1,
                 last_seen=1780000000, total=4, by_name=1),
            dict(name="Brume#FR", ally_wins=0, ally_losses=0, enemy_wins=0, enemy_losses=1,
                 last_seen=1780001000, total=1, by_name=0)]
    calls = []

    def load(match_id, account):
        calls.append((match_id, account))
        return dict(tracked="Rivage#FR", players=rows)

    monkeypatch.setattr(VIEW_COG, "load_encounters", load)
    cog = VIEW_COG.LolMatchViews.__new__(VIEW_COG.LolMatchViews)
    ctx = RecordingContext("lolview_open_encounters_EUW1_123_5")
    asyncio.run(cog.on_open(ctx))
    assert ctx.calls[0] == ("defer", {"ephemeral": True})
    reply = ctx.calls[-1][2]
    assert reply["ephemeral"] is True
    assert "Rivage#FR" in reply["embeds"].description and "4 rencontres" in reply["embeds"].description
    assert "Riot ID complet" in reply["embeds"].footer
    assert "Liste indisponible" in reply["embeds"].footer
    select = RecordingContext(reply["components"][0].components[0].custom_id)
    select.values = ["1"]
    asyncio.run(cog.on_encounter(select))
    assert select.calls[0] == ("defer", {"edit_origin": True})
    assert select.calls[-1][0] == "edit_origin"
    embed = select.calls[-1][1]["embeds"]
    assert "Brume#FR" in embed.description and "1 rencontre" in embed.description
    assert [f.value for f in embed.fields] == ["Aucune partie", "**0 V** · **1 D**", "<t:1780001000:D>"]
    assert calls == [("EUW1_123", 5)] * 2
    select.values = ["8"]
    asyncio.run(cog.on_encounter(select))
    assert select.calls[-1][1]["components"] == []
    rows.clear()
    asyncio.run(cog.on_open(ctx))
    assert ctx.calls[-1][2]["components"] == [] and ctx.calls[-1][2]["ephemeral"]


def test_encounter_pages_keep_the_player_and_reset_on_selection(monkeypatch):
    def player(name, first):
        games = [dict(match_id=f"EUW1_{first-i}", id_participant=i % 10, date=1780000000-i*3600,
                      won=i % 2 == 0, together=True) for i in range(11)]
        return dict(name=name, total=11, last_seen=games[0]["date"], games=games,
                    ally_wins=6, ally_losses=5, enemy_wins=0, enemy_losses=0, by_name=0)

    data = dict(tracked="Rivage#FR", players=[player("Nova#EUW", 111), player("Brume#FR", 211)])
    monkeypatch.setattr(VIEW_COG, "load_encounters", lambda match, account: data)
    cog = VIEW_COG.LolMatchViews.__new__(VIEW_COG.LolMatchViews)

    def edit(callback, custom_id, values=None):
        ctx = RecordingContext(custom_id)
        ctx.values = values
        asyncio.run(callback(ctx))
        assert ctx.calls[0] == ("defer", {"edit_origin": True})
        assert ctx.calls[-1][0] == "edit_origin"
        reply = ctx.calls[-1][1]
        menu, nav = reply["components"]
        return reply["embeds"].fields[-1], menu.components[0], nav.components

    field, menu, buttons = edit(cog.on_encounter, "lolview_encounter_EUW1_123_5", ["1"])
    assert "1/3" in field.name and "211#1" in field.value and "207#5" in field.value
    assert buttons[0].disabled and not buttons[1].disabled
    lines = field.value.splitlines()
    for page in [2, 3]:
        field, menu, buttons = edit(cog.on_encounter_page, buttons[1].custom_id)
        assert f"{page}/3" in field.name and menu.options[1].default
        lines.extend(field.value.splitlines())
    assert len(lines) == 11 and buttons[1].disabled and not buttons[0].disabled
    for i, line in enumerate(lines):
        assert f"(https://www.leagueofgraphs.com/fr/match/euw/{211-i}#{i%10+1})" in line
    field, menu, buttons = edit(cog.on_encounter_page, buttons[0].custom_id)
    assert "2/3" in field.name and menu.options[1].default
    field, menu, buttons = edit(cog.on_encounter, menu.custom_id, ["0"])
    assert "1/3" in field.name and menu.options[0].default and "111#1" in field.value


def test_encounter_links_only_use_valid_euw_games_and_historical_participants():
    game = dict(match_id="EUW1_234", date=1780000000, won=False, together=False)
    for index in (None, -1, 10, "invalid"):
        line = VIEW_COG.encounter_game_line(dict(game, id_participant=index))
        assert "Défaite · Adversaires" in line and line.endswith("/euw/234)")
    for match_id in (None, "NA1_234", "EUW1_123) [autre](https://exemple.fr", "EUW1_"):
        line = VIEW_COG.encounter_game_line(dict(game, match_id=match_id))
        assert "Lien indisponible" in line and "https" not in line


def test_match_view_callbacks_acknowledge_then_respond_and_handle_errors():
    old = VIEW_COG.load_pages
    try:
        pages = VIEWS.build_progress_pages(example_match(), [])
        VIEW_COG.load_pages = lambda *args: pages
        cog = VIEW_COG.LolMatchViews.__new__(VIEW_COG.LolMatchViews)
        for kind in ("teamfight", "ganks", "analysis", "progress"):
            ctx = RecordingContext(f"lolview_open_{kind}_EUW1_123_5")
            asyncio.run(cog.on_open(ctx))
            assert ctx.calls[0] == ("defer", {"ephemeral": True})
            assert ctx.calls[-1][2]["embeds"] is pages[0]
            nav = RecordingContext(f"lolview_page_{kind}_EUW1_123_5_1_next")
            asyncio.run(cog.on_page(nav))
            assert nav.calls[0] == ("defer", {"edit_origin": True})
            assert nav.calls[-1][1]["embeds"] is pages[1]
        VIEW_COG.load_pages = lambda *args: None
        ctx = RecordingContext("lolview_open_analysis_EUW1_123_5")
        asyncio.run(cog.on_open(ctx))
        assert "plus disponibles" in ctx.calls[-1][1]
        def fail(*args):
            raise RuntimeError("DB unavailable")
        VIEW_COG.load_pages = fail
        asyncio.run(cog.on_open(ctx))
        assert "Impossible" in ctx.calls[-1][1]
        assert ctx.calls[-1][2]["components"] == []
    finally:
        VIEW_COG.load_pages = old


def test_match_view_timeout_returns_a_terminal_response():
    import time
    old_load, old_timeout = VIEW_COG.load_pages, VIEW_COG.LOAD_TIMEOUT
    try:
        VIEW_COG.load_pages = lambda *args: time.sleep(0.02)
        VIEW_COG.LOAD_TIMEOUT = 0.001
        ctx = RecordingContext("lolview_page_progress_EUW1_123_5_1_next")
        cog = VIEW_COG.LolMatchViews.__new__(VIEW_COG.LolMatchViews)
        asyncio.run(cog.on_page(ctx))
        assert ctx.calls[0] == ("defer", {"edit_origin": True})
        assert "trop de temps" in ctx.calls[-1][1]["content"]
    finally:
        VIEW_COG.load_pages, VIEW_COG.LOAD_TIMEOUT = old_load, old_timeout


def teamfight_rows(count=17):
    rows = []
    for index in range(count):
        common = {"fight_id": index + 1, "start_ms": index * 60000, "end_ms": index * 60000 + 30000,
                  "team": 100, "winner": "100", "is_teamfight": True, "fight_type": "3v3",
                  "fight_kills": 2, "fight_deaths": 0, "fight_assists": 3}
        rows.extend([
            {**common, "tracked": True, "damage_frame_window": 1000,
             "damage_window_estimated": 99999, "damage_taken_frame_window": None},
            {**common, "tracked": False, "damage_frame_window": 3000},
            {**common, "team": 200, "tracked": False, "damage_frame_window": 9000},
        ])
    return rows


def test_teamfight_view_uses_frame_damage_correct_team_share_and_all_fights():
    pages = VIEWS.build_teamfight_pages(example_match(), teamfight_rows())
    assert "**17** teamfights" in pages[0].fields[0].value
    assert "**17** gagnés" in pages[0].fields[0].value
    chronology = [p for p in pages if "Chronologie" in p.title]
    assert sum(len(p.fields) for p in chronology) == 17
    for page in pages:
        assert page.color == 0xE74C3C
        assert len(page.fields) <= 5
        assert all(len(f.value) <= 1024 for f in page.fields)
        assert sum(len(f.name) + len(f.value) for f in page.fields) + len(page.description) + len(page.title) + len(page.footer) <= 6000
    detail = chronology[0].fields[0].value
    assert "**1 000**" in detail and "25 % équipe" in detail
    assert "99 999" not in detail
    assert "**—** reçus" in detail
    no_participation = VIEWS.build_teamfight_pages(example_match(), [{"fight_id": 1, "tracked": False}])
    assert "Aucun combat" in no_participation[0].fields[0].value
    missing = VIEWS.build_teamfight_pages(example_match(), [], False)
    assert "pas disponibles" in missing[0].fields[0].value


def gank_events(count=17):
    return [{"timestamp_ms": i * 30000, "lane": "mid", "team_id": 200,
             "jungler_champion": "Viego", "outcome": "trade",
             "detection_source": "inferred_combat", "confidence": 0.9,
             "jungler_kills": 1, "jungler_deaths": 0, "jungler_assists": 1}
            for i in range(count)]


def test_ganks_use_player_team_strict_success_and_laning_window():
    match = {**example_match(), "id_participant": 7}
    events = gank_events() + [
        {"timestamp_ms": 839999, "team_id": 100, "lane": "bot", "outcome": "success"},
        {"timestamp_ms": 840000, "team_id": 200, "lane": "top", "outcome": "success"},
        {"timestamp_ms": -1, "team_id": 200, "outcome": "success"},
    ]
    pages = VIEWS.build_gank_pages(match, {}, events)
    assert "**17** tentatives" in pages[0].fields[0].value
    assert "**0** succès stricts (0 %)" in pages[0].fields[0].value
    assert "**17** échanges" in pages[0].fields[0].value
    assert "**1** tentatives" in pages[0].fields[1].value
    chronology = [p for p in pages if "Chronologie" in p.title]
    assert sum(len(p.fields) for p in chronology) == 18
    assert chronology[0].fields[0].name.startswith("🔵")
    assert chronology[-1].fields[-1].name.startswith("🔴 13:59")
    for page in pages:
        assert page.color == 0x2ECC71
        assert len(page.fields) <= 5
        assert all(len(f.value) <= 1024 for f in page.fields)
        assert sum(len(f.name) + len(f.value) for f in page.fields) + len(page.description) + len(page.title) + len(page.footer) <= 6000
    assert VIEWS.tracked_team({"id_participant": 4}) == 100
    assert VIEWS.tracked_team({"id_participant": 5}) == 200


def test_ganks_handle_old_data_empty_unsupported_mode_and_unknown_team():
    match = {**example_match(), "id_participant": 0}
    assert VIEWS.gank_outcome({"successful": True}) == "Issue non renseignée"
    old_event = {"timestamp_ms": 1000, "team_id": 100, "successful": True}
    page = VIEWS.build_gank_pages(match, {}, [old_event])[0]
    assert "**1** issues inconnues" in page.fields[0].value
    assert "**0** succès stricts (—)" in page.fields[0].value
    empty = VIEWS.build_gank_pages(match, {"total_ganks_made": 0}, [])[0]
    assert "**0** tentatives" in empty.fields[0].value
    missing = VIEWS.build_gank_pages(match, {}, [], False)[0]
    assert "Données indisponibles" in missing.fields[0].name
    unsupported = VIEWS.build_gank_pages({**match, "mode": "ARAM"}, {}, [])[0]
    assert "Mode non pris en charge" in unsupported.fields[0].name
    unknown = VIEWS.build_gank_pages(example_match(), {}, [])[0]
    assert "Équipe inconnue" in unknown.fields[0].name


def test_new_button_labels_colors_and_settings_are_user_facing():
    buttons = [button for row in VIEWS.make_match_buttons("EUW1_123", 5) for button in row.components]
    assert [b.label for b in buttons] == ["⚔️ Teamfight", "🌿 Ganks", "📊 Détail du score", "💰 Différentiel d’or", "🗺️ Carte de la partie", "👥 Caractéristiques des joueurs"]
    assert [b.style for b in buttons] == [4, 3, 1, 2, 2, 2]
    assert [b.custom_id for b in buttons] == [f"lolview_open_{kind}_EUW1_123_5" for kind in ("teamfight", "ganks", "score", "gold", "map", "players")]
    source = (COG_DIR / "settings_records.py").read_text(encoding="utf-8")
    assert "PR42" not in source and "PR43" not in source
    for layout in ("compact", "sections"):
        embed = SETTINGS.settings_embed(PREFS.RecordPreferences(layout))
        assert "PR4" not in embed.fields[0].value


def test_new_view_loaders_dispatch_and_preserve_legacy_views():
    names = (("teamfight", "load_teamfights", "build_teamfight_pages", (example_match(), teamfight_rows(), True)),
             ("ganks", "load_ganks", "build_gank_pages", ({**example_match(), "id_participant": 7}, {}, gank_events(), True)),
             ("analysis", "load_analysis", "build_analysis_pages", (example_match(), [], False)),
             ("progress", "load_progress", "build_progress_pages", (example_match(), [])))
    for kind, loader_name, builder_name, data in names:
        old = getattr(VIEW_COG, loader_name)
        calls = []
        def loader(match_id, joueur):
            calls.append((match_id, joueur))
            return data
        try:
            setattr(VIEW_COG, loader_name, loader)
            actual = VIEW_COG.load_pages(kind, "EUW1_123", 5)
            expected = getattr(VIEWS, builder_name)(*data)
            assert [p.title for p in actual] == [p.title for p in expected]
            assert calls == [("EUW1_123", 5)]
        finally:
            setattr(VIEW_COG, loader_name, old)


def sample_details_match():
    participants = [{"participantId": i + 1, "puuid": f"p{i}", "teamId": 100 if i < 5 else 200}
                    for i in range(10)]
    frames = []
    for minute in (0, 1, 2, 4):
        frames.append({"timestamp": minute * 60000, "participantFrames": {
            str(i + 1): {"totalGold": 500 + minute * (200 if i < 5 else 100)} for i in range(10)
        }})
    # Le joueur suivi est rouge et la liste de scoring a déjà été réordonnée.
    order = list(range(5, 10)) + list(range(5))
    summaries = [{"index": i, "score": 9 - i * .5, "rank": i + 1, "is_mvp": i == 0,
                  "is_ace": i == 5, "role": "MID",
                  "breakdown": {key: 8 - i * .5 for key, _ in DETAILS.DIMENSIONS}} for i in range(10)]
    return types.SimpleNamespace(
        last_match="EUW1_123", id_compte=5, puuid="p7",
        match_detail={"info": {"participants": participants}},
        data_timeline={"info": {"frames": frames}},
        thisPuuidListe=[f"p{i}" for i in order],
        thisRiotIdListe=[f"Player{i}" for i in order], thisRiotTagListe=["TEST"] * 10,
        thisChampNameListe=["Ahri"] * 10,
        get_all_players_performance_summary=lambda: summaries,
    )


def test_encounter_history_failure_cannot_break_scores_or_other_queues(monkeypatch):
    match = sample_details_match()
    writes, reads = [], []

    def missing_history(info, read):
        reads.append(info.last_match)
        raise RuntimeError("Historique absent")

    monkeypatch.setattr(DETAILS, "snapshot_encounters", missing_history)
    monkeypatch.setattr(DETAILS, "requete_perso_bdd", lambda sql, params=None: writes.append(params))
    for mode in ("RANKED", "FLEX", "ARAM"):
        match.thisQ = mode
        assert DETAILS.save_recap_details(match)
        data = json.loads(writes[-1]["data"])
        assert len(data["scores"]) == 10 and "encounters" not in data and match.encounter_count == 0
    assert reads == ["EUW1_123"]


def test_gold_minute_sampling_uses_all_ten_actual_teams_and_preserves_gaps():
    info = sample_details_match()
    participants = info.match_detail["info"]["participants"]
    original = info.data_timeline["info"]["frames"]
    partial = {**original[2], "timestamp": 179000, "participantFrames": {
        str(i + 1): {"totalGold": 99999} for i in range(10)
    }}
    incomplete = {"timestamp": 180000, "participantFrames": {"1": {"totalGold": 30000}}}
    timeline = {"info": {"frames": [*original, partial, incomplete]}}
    actual = DETAILS.minute_gold(timeline, participants)
    assert [p["minute"] for p in actual] == [0, 1, 2, 4]
    assert actual[1] == {"minute": 1, "blue": 3500, "red": 3000}
    assert actual[2]["blue"] - actual[2]["red"] == 1000
    assert DETAILS.minute_gold(timeline, participants[:9]) == []
    assert DETAILS.minute_gold(None, participants) == []
    # Une dernière frame partielle ne peut pas écraser la minute entière.
    assert DETAILS.minute_gold({"info": {"frames": [original[1], {**partial, "timestamp": 60001}]}}, participants)[0]["blue"] == 3500


def test_details_snapshot_uses_puuid_after_red_team_reordering_and_finite_scores():
    import numpy as np
    info = sample_details_match()
    summaries = info.get_all_players_performance_summary()
    summaries[2]["score"] = np.float64(8)
    summaries[2]["rank"] = np.int64(3)
    summaries[2]["is_mvp"] = np.bool_(False)
    summaries[2]["breakdown"]["combat_value"] = float("nan")
    info.get_all_players_performance_summary = lambda: summaries
    data = DETAILS.snapshot(info)
    tracked = [p for p in data["scores"] if p["tracked"]]
    assert len(tracked) == 1
    assert tracked[0]["riot_id"] == "Player7" and tracked[0]["player_index"] == 2
    assert tracked[0]["team"] == 200 and data["scores"][5]["team"] == 100
    assert tracked[0]["combat_value"] is None
    json.dumps(data, allow_nan=False)
    assert data["gold"][1]["blue"] - data["gold"][1]["red"] == 500


def test_v3_score_snapshot_keeps_formula_inputs_and_explains_missing_timeline():
    info = sample_details_match()
    original = info.get_all_players_performance_summary()
    for summary in original:
        summary.update(scoring_version='3.0', statistical_score=7.25, contribution_score=6.5,
                       utility_score=8, timeline_available=False,
                       scoring_inputs={'ally_healing': 12000, 'ally_shielding': 4000, 'cc_seconds': 30})
    data = DETAILS.snapshot(info)
    assert data['scores'][0]['scoring_version'] == '3.0'
    assert data['scores'][0]['scoring_inputs']['ally_healing'] == 12000
    pages = DETAILS.build_score_pages(example_match(), data['scores'])
    values = '\n'.join(field.value for page in pages for field in page.fields)
    assert '70 % statistiques' in values
    assert '30 % contribution' in values
    assert 'Timeline indisponible' in values


def test_score_pages_show_dimensions_comparison_and_all_ten_players():
    scores = DETAILS.snapshot(sample_details_match())["scores"]
    pages = DETAILS.build_score_pages(example_match(), scores)
    assert len(pages) == 4
    assert "Player7#TEST" in pages[0].fields[0].value
    assert "**8/10**" in pages[0].fields[0].value
    assert "**3/10**" in pages[0].fields[0].value
    assert all(label in pages[0].fields[1].value for _, label in DETAILS.DIMENSIONS)
    assert "Player5#TEST" in pages[1].description
    assert "Écart **-1.0 pt**" in pages[1].fields[0].value
    assert sum(len(p.fields) for p in pages if "Classement" in p.title) == 10
    for page in pages:
        assert len(page.fields) <= 5
        assert all(len(f.value) <= 1024 and len(f.name) <= 256 for f in page.fields)
        assert sum(len(f.name) + len(f.value) for f in page.fields) + len(page.description) + len(page.title) + len(page.footer) <= 6000
    assert "Données indisponibles" in DETAILS.build_score_pages(example_match(), [])[0].title
    scores[2]["combat_value"] = None
    assert "Écart **—**" in DETAILS.build_score_pages(example_match(), scores)[1].fields[0].value


def test_explanations_are_saved_only_for_tracked_puuid_and_render_within_limits(monkeypatch):
    info = sample_details_match()
    info.player_metrics_liste = [types.SimpleNamespace(explanation_context={'version': 1}) for _ in range(10)]
    calls = []
    detail = {'version': 1, 'dimensions': [
        {'key': key, 'title': title, 'score': 2, 'summary': 'Ce qui limite la note : critère suivi.',
         'components': [{'label': f'Critère {i}', 'score': 2, 'weight': 1/7, 'points': 2/7,
                         'neutral': False, 'observation': 'Observation du joueur suivi.',
                         'reference': 'Barème sauvegardé de cette partie.'} for i in range(7)]}
        for key, title in DETAILS.DIMENSIONS]}
    def explain(metrics):
        calls.append(metrics)
        return detail
    monkeypatch.setattr(DETAILS, 'build_dimension_explanations', explain)
    data = json.loads(json.dumps(DETAILS.snapshot(info), allow_nan=False))
    assert calls == [info.player_metrics_liste[2]]
    assert [p['player_index'] for p in data['scores'] if 'dimension_explanations' in p] == [2]
    # Never render another player's detailed data, even if present in an old payload.
    data['scores'][0]['dimension_explanations'] = {'version': 1, 'dimensions': [
        {'title': 'NEVER DISPLAY', 'score': 10}]}
    pages = DETAILS.build_score_pages(example_match(), data['scores'])
    explained = [p for p in pages if 'Pourquoi cette note' in p.title]
    assert len(explained) == 10
    for _, title in DETAILS.DIMENSIONS:
        assert sum(title in p.title for p in explained) == 2
    assert all('Player7#TEST' in p.description for p in explained)
    assert all('NEVER DISPLAY' not in p.title for p in pages)
    for page in pages:
        assert len(page.fields) <= 5
        assert all(len(f.value) <= 900 and len(f.name) <= 256 for f in page.fields)
        assert sum(len(f.name) + len(f.value) for f in page.fields) + len(page.description) + len(page.title) + len(page.footer) <= 6000
    assert sum('Comment retrouver la note' == f.name for p in pages for f in p.fields) == 5
    assert len([p for p in pages if 'Comparaison' in p.title]) == 1
    assert sum(len(p.fields) for p in pages if 'Classement' in p.title) == 10


def test_old_recap_explains_why_details_are_missing():
    scores = DETAILS.snapshot(sample_details_match())['scores']
    scores[2].pop('explanation_status', None)
    for version in (None, 999):
        scores[2]['dimension_explanations'] = {'version': version, 'dimensions': []}
        pages = DETAILS.build_score_pages(example_match(), scores)
        assert not any('Pourquoi cette note' in p.title for p in pages)
        assert any("n'ont pas été sauvegardés" in f.value for p in pages for f in p.fields)


@pytest.mark.parametrize('failure', ['missing_metrics', 'missing_context', 'inconsistent_context', 'invalid_context'])
def test_fresh_recap_records_explanation_failure_without_losing_other_data(scoring_modules, caplog, failure):
    match = calculate(match_fixture(scoring_modules, tracked=7))
    match.last_match, match.id_compte = 'EUW1_123', 5
    index = match.thisPuuidListe.index(match.puuid)
    metrics = match.player_metrics_liste[index]
    # Keep the computed summaries available, as with mixed loaded module versions.
    summaries = match.get_all_players_performance_summary()
    match.get_all_players_performance_summary = lambda: summaries
    if failure == 'missing_metrics':
        match.player_metrics_liste = []
    elif failure == 'missing_context':
        metrics.explanation_context = {}
    elif failure == 'inconsistent_context':
        metrics.combat_value += 1
    else:
        metrics.explanation_context['unserializable'] = {object()}
    data = DETAILS.snapshot(match)
    json.dumps(data, allow_nan=False)
    assert len(data['scores']) == 10
    player = next(p for p in data['scores'] if p['tracked'])
    assert player['explanation_status'] == failure
    assert 'dimension_explanations' not in player
    assert f'match=EUW1_123 compte=5 index={index} scoring=5.1 raison={failure}' in caplog.text
    values = '\n'.join(f.value for p in DETAILS.build_score_pages(example_match(), data['scores']) for f in p.fields)
    assert "anomalie à vérifier" in values
    assert "inclura leur explication" not in values


def test_unknown_old_recap_does_not_claim_that_age_explains_missing_details():
    scores = DETAILS.snapshot(sample_details_match())['scores']
    for player in scores:
        player.pop('explanation_status', None)
    values = '\n'.join(f.value for p in DETAILS.build_score_pages(example_match(), scores) for f in p.fields)
    assert "ne permettent pas de savoir" in values


@pytest.mark.parametrize('tracked', [1, 6, 10])
def test_real_scoring_snapshot_roundtrip_explains_only_recap_player(scoring_modules, tracked):
    match = calculate(match_fixture(scoring_modules, tracked=tracked))
    scores = json.loads(json.dumps(DETAILS.snapshot(match), allow_nan=False))['scores']
    saved = [p for p in scores if 'dimension_explanations' in p]
    assert len(saved) == 1 and saved[0]['tracked']
    assert saved[0]['riot_id'] == f'Player{tracked}'
    for dimension in saved[0]['dimension_explanations']['dimensions']:
        assert dimension['score'] == pytest.approx(saved[0][dimension['key']], abs=.051)
    pages = DETAILS.build_score_pages(example_match(), scores)
    assert any('Pourquoi cette note' in p.title for p in pages)
    assert sum(f.name == 'Comment retrouver la note' for p in pages for f in p.fields) == 5


def test_v4_command_displays_current_duration_references(scoring_modules):
    import ast
    tree = ast.parse((COG_DIR / 'lol_scoring.py').read_text(encoding='utf-8'))
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'generate_role_baselines_embed')
    env = {'interactions': types.SimpleNamespace(Embed=FakeEmbed), 'BREAKDOWN_BASELINES': None,
           'score_calculation_text': DETAILS.score_calculation_text}
    exec(compile(ast.Module(body=[function], type_ignores=[]), 'lol_scoring.py', 'exec'), env)
    match = calculate(match_fixture(scoring_modules, tracked=6, duration=1200))
    m = match.player_metrics_liste[0]
    embed = env['generate_role_baselines_embed'](match.get_performance_summary_for_player(0), {}, m, match, 0)
    assert '20.0 min' in embed.description and 'v5.1' in embed.description
    assert '6,75 → 7' in embed.description
    assert len(embed.fields) == 5
    assert all(len(f.value) < 1000 for f in embed.fields)
    assert '1.0` - `3.0' not in '\n'.join(f.value for f in embed.fields)


@pytest.mark.parametrize(('mode', 'version'), [('FLEX', '5.0'), ('RANKED', '5.1')])
def test_snapshot_keeps_original_duration_scale_and_bonus_points(scoring_modules, mode, version):
    match = match_fixture(scoring_modules, tracked=6, duration=1200)
    match.thisQ = mode
    calculate(match)
    scores = json.loads(json.dumps(DETAILS.snapshot(match), allow_nan=False))['scores']
    player = next(p for p in scores if p['tracked'])
    assert player['scoring_version'] == version
    assert player['dimension_explanations']['duration_minutes'] == 20
    match.player_metrics_liste[0].game_minutes = 40
    pages = DETAILS.build_score_pages(example_match(), scores)
    text = '\n'.join(p.description + '\n' + '\n'.join(f.value for f in p.fields) for p in pages)
    assert f'v{version}' in text and 'Durée : 20 min' in text
    assert '+0,60 point(s)' in text  # two first actions and one early solo kill
    if mode == 'RANKED':
        assert '6,75 → 7' in text and '8,30 → 9' in text
        assert 'Base **' in text and '/10** en Ranked' in text
        assert all(p['ranked_calibration'] for p in scores)
    else:
        assert 'en Ranked' not in text


def test_v5_has_one_complete_page_per_dimension_and_keeps_legacy_snapshots(scoring_modules):
    match = calculate(match_fixture(scoring_modules, tracked=4))
    scores = json.loads(json.dumps(DETAILS.snapshot(match), allow_nan=False))['scores']
    player = next(p for p in scores if p['tracked'])
    original = json.dumps(scores)
    pages = DETAILS.build_score_pages(example_match(), scores)
    explained = [p for p in pages if 'Pourquoi cette note' in p.title]
    assert len(explained) == 5
    for p in explained:
        assert 1 < len(p.fields) <= 6
        assert p.fields[-1].name == 'Comment retrouver la note'
        assert all(len(f.value) <= 900 for f in p.fields)
        assert sum(len(f.name)+len(f.value) for f in p.fields)+len(p.description)+len(p.title)+len(p.footer) < 6000
    assert json.dumps(scores) == original
    # Persisted historical values never run through today's curves.
    player.pop('ranked_calibration')
    player['scoring_version'] = '4.0'
    player['dimension_explanations']['scoring_version'] = '4.0'
    player['dimension_explanations']['dimensions'][0]['score'] = 1.234
    pages = DETAILS.build_score_pages(example_match(), scores)
    assert any('affiché **1,2/10**' in f.value for p in pages for f in p.fields)


def test_gold_callback_acknowledges_before_loading_uploads_png_and_handles_missing_data():
    old = VIEW_COG.gold_response
    cog = VIEW_COG.LolMatchViews.__new__(VIEW_COG.LolMatchViews)
    try:
        ctx = RecordingContext("lolview_open_gold_EUW1_123_5")
        embed = DETAILS.gold_embed({**example_match(), "id_participant": 7}, [{"minute": 1, "blue": 5000, "red": 4000}])
        def load(match_id, joueur, page, mode):
            assert ctx.calls[0] == ("defer", {"ephemeral": True})
            assert (match_id, joueur, page, mode) == ("EUW1_123", 5, 0, "relative")
            return embed, b"fake-png"
        VIEW_COG.gold_response = load
        asyncio.run(cog.on_open(ctx))
        payload = ctx.calls[-1][2]
        assert payload["ephemeral"] is True and payload["embeds"] is embed
        assert payload["file"].file_name == "gold_diff.png"
        assert payload["file"].file.getvalue() == b"fake-png"
        assert embed.image.url == "attachment://gold_diff.png"
        assert len(payload["components"][0].components) == 3
        VIEW_COG.gold_response = lambda *args: None
        asyncio.run(cog.on_open(ctx))
        assert "plus disponibles" in ctx.calls[-1][1]
        VIEW_COG.gold_response = lambda *args: (DETAILS.gold_embed(example_match(), []), None)
        asyncio.run(cog.on_open(ctx))
        assert "file" not in ctx.calls[-1][2]
        assert "Données indisponibles" in ctx.calls[-1][2]["embeds"].fields[0].name
    finally:
        VIEW_COG.gold_response = old


def test_gold_callback_timeout_and_failure_end_the_response():
    import time
    old, timeout = VIEW_COG.gold_response, VIEW_COG.LOAD_TIMEOUT
    cog = VIEW_COG.LolMatchViews.__new__(VIEW_COG.LolMatchViews)
    try:
        VIEW_COG.LOAD_TIMEOUT = .001
        VIEW_COG.gold_response = lambda *args: time.sleep(.02)
        ctx = RecordingContext("lolview_open_gold_EUW1_123_5")
        asyncio.run(cog.on_open(ctx))
        assert "trop de temps" in ctx.calls[-1][1]
        def fail(*args):
            raise RuntimeError("plot unavailable")
        VIEW_COG.gold_response = fail
        VIEW_COG.LOAD_TIMEOUT = timeout
        asyncio.run(cog.on_open(ctx))
        assert "Impossible" in ctx.calls[-1][1]
        assert ctx.calls[-1][2]["components"] == []
    finally:
        VIEW_COG.gold_response, VIEW_COG.LOAD_TIMEOUT = old, timeout


def test_recap_snapshot_storage_is_bound_and_failure_is_nonfatal():
    old = DETAILS.requete_perso_bdd
    calls = []
    try:
        DETAILS.requete_perso_bdd = lambda sql, params=None: calls.append((sql, params))
        assert DETAILS.save_recap_details(sample_details_match())
        assert "ON CONFLICT" in calls[-1][0]
        assert calls[-1][1]["joueur"] == 5
        assert json.loads(calls[-1][1]["data"])["gold"][1]["blue"] == 3500
        def fail(*args):
            raise RuntimeError("no CREATE permission")
        DETAILS.requete_perso_bdd = fail
        assert DETAILS.save_recap_details(sample_details_match()) is False
    finally:
        DETAILS.requete_perso_bdd = old


def test_save_data_captures_details_after_match_save_on_new_and_existing_matches():
    # Exécuter la vraie méthode en isolant les anciennes dépendances du bot.
    import ast
    source = (MATCH_DIR / "save_data.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SaveDataMixin")
    method = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "save_data")
    calls = []
    async def tags(*args):
        return pd.DataFrame()
    namespace = {"asyncio": asyncio, "get_data_champ_tags": tags,
                 "sauvegarde_bdd": lambda *args, **kwargs: None,
                 "save_recap_details": lambda obj: calls.append("details")}
    code = ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[]))
    exec(compile(code, "save_data.py", "exec"), namespace)
    for existing in (False, True):
        calls.clear()
        namespace["lire_bdd_perso"] = lambda *a, **kw: pd.DataFrame([{"match_id": "EUW1_123"}]) if existing else pd.DataFrame()
        info = sample_details_match()
        info.thisDeaths, info.thisKDA, info.session, info.version = 1, 2.0, None, {"n": {"champion": "test"}}
        info._insert_match_data = lambda: calls.append("match")
        info._insert_participant_data = info._insert_other_match_data = info._insert_points_data = lambda: None
        asyncio.run(namespace["save_data"](info))
        assert calls == (["details"] if existing else ["match", "details"])


def test_gold_curve_is_relative_to_tracked_team_and_splits_sign_changes():
    points = [{"minute": 0, "blue": 1000, "red": 1000},
              {"minute": 1, "blue": 1400, "red": 1000},
              {"minute": 2, "blue": 1200, "red": 1600},
              {"minute": 4, "blue": 2000, "red": 1000}]
    blue, red = {**example_match(), "id_participant": 2}, {**example_match(), "id_participant": 7}
    assert DETAILS.gold_series(blue, points) == [(0, 0), (1, 400), (2, -400), (4, 1000)]
    assert DETAILS.gold_series(red, points) == [(0, 0), (1, -400), (2, 400), (4, -1000)]
    segments, colors = DETAILS.gold_segments(DETAILS.gold_series(blue, points))
    assert segments == [[(0, 0), (1, 400)], [(1, 400), (1.5, 0)], [(1.5, 0), (2, -400)]]
    assert colors == [DETAILS.GOLD_POSITIVE, DETAILS.GOLD_POSITIVE, DETAILS.GOLD_NEGATIVE]
    _, reverse = DETAILS.gold_segments(DETAILS.gold_series(red, points))
    assert reverse == [DETAILS.GOLD_NEGATIVE, DETAILS.GOLD_NEGATIVE, DETAILS.GOLD_POSITIVE]
    assert DETAILS.gold_segments([(0, 0), (1, 0)])[1] == [DETAILS.GOLD_ZERO]
    assert DETAILS.gold_segments([(0, 500)]) == ([], [])
    embed = DETAILS.gold_embed(red, points)
    assert "**-1 000**" in embed.fields[1].value
    assert "Alliés **400**" in embed.fields[2].value
    assert "Adversaires **1 000**" in embed.fields[2].value
    assert DETAILS.gold_series(example_match(), points) == []
    unknown = DETAILS.gold_embed(example_match(), points)
    assert unknown.fields[0].name == "Équipe inconnue" and unknown.image is None
