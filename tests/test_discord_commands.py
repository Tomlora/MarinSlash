"""Commandes Discord avec interactions.py, sans connexion au bot ni aux services."""
import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import interactions
import pandas as pd
import pytest
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def load(monkeypatch):
    # Le chargement normal de MatchLol ouvre la base et charge les modèles.
    for name in (
        "fonctions.gestion_bdd", "fonctions.permissions", "fonctions.autocomplete",
        "fonctions.lol_accounts", "fonctions.lol_season", "fonctions.channels_discord",
        "fonctions.match", "fonctions.match.riot_api", "fonctions.match.gank_laning_rules",
        "fonctions.match.gank_recap", "fonctions.match.score_explanations", "fonctions.match.records",
        "fonctions.match.scoring", "fonctions.api_calls", "fonctions.api_moba", "utils.emoji",
        "utils.lol", "utils.params", "skimage", "skimage.transform", "dataframe_image",
        "plotly", "plotly.express", "plotly.graph_objects", "matplotlib", "matplotlib.pyplot",
        "matplotlib.collections", "matplotlib.colors", "humanize",
    ):
        monkeypatch.setitem(sys.modules, name, MagicMock())

    def load_module(name):
        path = ROOT / (name.replace(".", "/") + ".py")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    return load_module


@pytest.fixture
def ctx():
    return SimpleNamespace(
        author=SimpleNamespace(id=42, nickname="Tom"), author_id=42, guild_id=7,
        defer=AsyncMock(), send=AsyncMock(), send_modal=AsyncMock(),
    )


@pytest.mark.parametrize("owner", [True, False])
def test_spank_sends_once(load, ctx, owner):
    cog = load("cogs.divers")
    cog.isOwner_slash.return_value = owner
    ctx.guild = SimpleNamespace(fetch_member=AsyncMock())
    member = SimpleNamespace(id=123, mention="Joueur")
    asyncio.run(cog.Divers.spank_slash.callback(None, ctx, member))
    ctx.guild.fetch_member.assert_awaited_once_with(123 if owner else 42)
    ctx.send.assert_awaited_once()


@pytest.mark.parametrize("player, fmt", [("Dawn", "PNG"), ("Djingo", "GIF")])
def test_solokill_visual(load, ctx, player, fmt):
    cog = load("cogs.divers")
    cog.lire_bdd_perso.return_value = pd.DataFrame([{"total": 42, "daily": 2}]).T
    asyncio.run(cog.Divers.solokill.callback(None, ctx, player))
    params = cog.lire_bdd_perso.call_args.kwargs["params"]
    assert params["discord"] == cog.SOLOKILL_PLAYERS[player]
    with Image.open(ctx.send.call_args.kwargs["files"].file) as image:
        assert image.format == fmt
        assert (image.n_frames > 1) == (fmt == "GIF")


def test_theme_both_inputs_update_the_same_owned_row(load, ctx):
    cog = load("cogs.lol_theme")
    obj = object.__new__(cog.ThemeCog)
    obj.modal_cache = {}
    cog.lire_bdd_perso.return_value = {0: {"index": 9, "r_texte": 0, "g_texte": 1, "b_texte": 2}}
    cog.requete_perso_bdd.return_value = 1
    edit = cog.ThemeCog.theme_modifier.callback
    asyncio.run(edit(obj, ctx, "L'été", "texte", "#112233"))
    asyncio.run(edit(obj, ctx, "L'été", "texte"))
    ctx.send_modal.assert_awaited_once()
    ctx.responses = {"r_value": "17", "g_value": "34", "b_value": "51"}
    asyncio.run(cog.ThemeCog.on_modal_theme_modifier.callback(obj, ctx))
    assert cog.requete_perso_bdd.call_count == 2
    for call in cog.requete_perso_bdd.call_args_list:
        assert "L'été" not in call.args[0]
        assert call.kwargs["dict_params"] == dict(idx=9, name="L'été", discord="42", r=17, g=34, b=51)
    cog.lire_bdd_perso.return_value = {}
    asyncio.run(edit(obj, ctx, "Autre", "texte", "#112233"))
    assert cog.requete_perso_bdd.call_count == 2


@pytest.mark.parametrize("stat", [1, 2, 3, 4])
def test_objective_choice_and_removal(load, ctx, stat):
    cog = load("cogs.lol_objectifs")
    cmd = cog.LoLObjectifs.objectif_definir
    assert [str(o.name) for o in cmd.options if o.required] == ["riot_id", "statistique"]
    for remove in (False, True):
        asyncio.run(cmd.callback(None, ctx, "joueur", stat, "EUW", 6, remove))
        cog.set_active_objective.assert_called_with(7, 42, "joueur", "EUW", stat, None if remove else 6)


@pytest.mark.parametrize("options, season", [({}, None), ({"periode": "saison"}, 16), ({"saison": 14}, 14)])
def test_peak_scope(load, ctx, options, season):
    cog = load("cogs.peak_elo")
    cog.resolve_season = AsyncMock(side_effect=lambda s: s or 16)
    obj = SimpleNamespace(_send_leaderboard=AsyncMock())
    asyncio.run(cog.PeakElo.lol_peak_elo.callback(obj, ctx, **options))
    query = cog.lire_bdd_perso.call_args
    assert ("v_peak_elo_season" in query.args[0]) == (season is not None)
    assert query.kwargs["params"].get("season") == season
    assert obj._send_leaderboard.call_args.kwargs["show_season"] == (season is None)


@pytest.mark.parametrize("mode, winner", [("kills", "A"), ("solokills", "B")])
def test_kills_applies_limit_after_ranking(load, ctx, mode, winner):
    cog = load("cogs.analyseLoL")
    cog.resolve_season = AsyncMock(return_value=16)
    cog.get_data_matchs = Mock(return_value=pd.DataFrame([
        dict(riot_id=name, solokills=kills, penta=penta, quadra=0, triple=0, double=0)
        for name, kills, penta in [("A", 1, 2), ("B", 3, 0), ("B", 3, 0), ("C", 2, 0)]
    ]))
    cog.Paginator = Mock()
    cog.Paginator.create_from_embeds.return_value.send = AsyncMock()
    cmd = cog.analyseLoL.stats_lol_kills
    assert "calcul" not in [str(o.name) for o in cmd.options]
    asyncio.run(cmd.callback(SimpleNamespace(bot=None), ctx, classement=mode, top=1))
    output = cog.Paginator.create_from_embeds.call_args.args[1].description
    assert output.strip().startswith(f"**{winner}**")
    assert len(output.strip().splitlines()) == 1
    if mode == "solokills":
        assert "3.00 par partie" in output


def test_ganks_accept_match_without_player(load, ctx):
    view = load("fonctions.gank_match")
    cog = load("cogs.ganks")
    for cmd in (cog.Ganks.resume, cog.Ganks.events):
        assert not any(o.required for o in cmd.options)
        if cmd is cog.Ganks.resume:
            summary = pd.DataFrame([{"team_id": 100}]).T
            view.lire_bdd_perso.side_effect = [summary, pd.DataFrame()]
            title = "Analyse des ganks"
        else:
            events = pd.DataFrame([{"team_id": 100, "lane": "top"}]).T
            view.lire_bdd_perso.side_effect = [pd.DataFrame(), events]
            title = "Chronologie des ganks"
        asyncio.run(cmd.callback(SimpleNamespace(bot=None), ctx, match_id="123"))
        assert title in ctx.send.call_args.kwargs["embeds"].title
        assert view.lire_bdd_perso.call_args.kwargs["params"]["match_id"] == "EUW1_123"
    assert cog.Ganks.lanes.options[0].required


def test_scoring_group(load):
    cls = load("cogs.lol_scoring").LolScore
    names = {cmd.resolved_name for cmd in vars(cls).values() if isinstance(cmd, interactions.SlashCommand)}
    assert names == {"scoring explain", "scoring history", "scoring baremes"}
