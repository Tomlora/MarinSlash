"""Rendu 1920 × 1080 indépendant du format modern, sans état graphique partagé."""

from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .image_modern_common import (
    HEIGHT, MARGIN, PALETTE, WIDTH, _as_float, _as_int, _draw_progress_bar,
    _draw_text, _fit_text, _font, _format_compact, _format_duration,
    _grade_from_rank, _gradient_background, _paste_with_alpha, _rounded_icon, _safe_get,
    draw_duo, draw_profile_badge, mix, readable,
)
from .image_modern_data import (
    _get_daily_stats, _get_player_summary, _get_rank, _participant_rank_text,
    _team_dragon_types, _team_totals,
)
from .image_modern_renderer import _draw_pro_logos, _preload_assets
from .image_modern_renderer_final import _dragon_badge
from .image_modern_renderer_polish import (
    _format_average_rank, _format_signed_gold, _gold_diff_for_index, _team_average_rank,
)
from .image_modern2027_theme import RecapTheme, load_theme
from .scoring_inputs import game_minutes, tracked_index


# Clé de l'icône, objectif Riot, libellé et repli pour les anciennes parties.
OBJECTIVES = (
    ("tower", "tower", "Tours", "thisTowerTeam"),
    ("inhibitor", "inhibitor", "Inhibs", "thisInhibTeam"),
    ("dragon", "dragon", "Dragons", "thisDragonTeam"),
    ("herald", "riftHerald", "Hérauts", "thisHeraldTeam"),
    ("baron", "baron", "Barons", "thisBaronTeam"),
    ("horde", "horde", "Voidgrubs", "thisHordeTeam"),
    ("elder", "elder", "Elders", "thisElderPerso"),
)


def _objective_pairs(match):
    """Les participants bruts restent dans l'ordre Riot, même quand les lignes sont inversées."""
    info = match.match_detail.get("info", {})
    team_id = _as_int(getattr(match, "teamId", None))
    if team_id not in (100, 200):
        team_id = 100 if match.thisId < 5 else 200
    opponent_id = 200 if team_id == 100 else 100
    teams = {_as_int(t.get("teamId")): t.get("objectives") or {} for t in info.get("teams", [])}
    elders = {}
    for p in info.get("participants", []):
        elder_count = (p.get("challenges") or {}).get("teamElderDragonKills")
        if elder_count is not None:
            elders[_as_int(p.get("teamId"))] = elder_count

    def count(side, key, attr):
        value = (teams.get(side, {}).get(key) or {}).get("kills")
        if key == "elder" and value is None:
            value = elders.get(side)
        if value is None and side == team_id:
            value = getattr(match, attr, None)
        return str(_as_int(value)) if value is not None else "—"

    return [(count(team_id, key, attr), count(opponent_id, key, attr))
            for _, key, _, attr in OBJECTIVES]


def _comparison(value, average, metric):
    """Direction de la variation, puis caractère favorable. Compare les chiffres visibles."""
    decimals = 2 if metric == "kda" else 1
    current = f"{value:.2f}" if metric == "kda" else str(int(value))
    current = current.replace(".", ",")
    if average is None:
        return current, "—", 0, False
    baseline = f"{average:.{decimals}f}".replace(".", ",")
    delta = round(value, decimals) - round(average, decimals)
    direction = (delta > 0) - (delta < 0)
    favorable = delta < 0 if metric == "deaths" else delta > 0
    return current, baseline, direction, favorable


@lru_cache(maxsize=12)
def _bold(size):
    return ImageFont.truetype("utils/font/DejaVuSans-Bold.ttf", size)


class _Recap:
    def __init__(self, match, assets, theme: RecapTheme, profile):
        self.match = match
        self.player_index = tracked_index(match)
        self.assets = assets
        self.theme = theme
        self.profile = profile
        self.canvas = (Image.new("RGBA", (WIDTH, HEIGHT), theme.background)
                       if theme.custom else _gradient_background())
        self.draw = ImageDraw.Draw(self.canvas)
        self.score = _as_float(getattr(match, "player_score", None))
        self.rank = _get_rank(match, self.player_index)
        self.muted = readable(theme.muted, theme.panel)
        self.text = readable(theme.text, theme.panel)
        self.accent = readable(theme.ally, theme.panel)

    def label(self, x, y, value, size=18, color=None, anchor="mm", *, bold=False, limit=None):
        font = _bold(size) if bold else _font(size)
        if limit:
            value = _fit_text(self.draw, value, font, limit)
        _draw_text(self.draw, (x, y), value, font, color or self.text, anchor=anchor)

    def box(self, bounds, fill=None, border=None, radius=14):
        self.draw.rounded_rectangle(bounds, radius=radius, fill=fill or self.theme.panel,
                                    outline=border or self.theme.border)

    def divider(self, x, top, bottom):
        self.draw.line((x, top, x, bottom), fill=self.theme.border)

    def icon(self, key, x, y, size=None, radius=5):
        asset = self.assets.get(key)
        if asset is not None:
            if size:
                asset = _rounded_icon(asset, size, radius)
            _paste_with_alpha(self.canvas, asset, (x, y))

    def header(self, daily, dif_lp):
        m, p, t = self.match, self.profile, self.theme
        left = t.panel if t.custom else PALETTE.panel_alt[:3]
        card = t.background if t.custom else (5, 18, 34)
        self.box((24, 20, 840, 154), left, radius=18)
        self.box((852, 20, 1370, 154), radius=18)
        self.box((1382, 20, 1896, 154), radius=18)
        self.icon("avatar", 43, 45, 82, 41)
        self.icon("player_champion", 138, 45, 82, 12)
        self.draw.ellipse((40, 42, 128, 130), outline=t.border, width=2)
        self.draw.rounded_rectangle((135, 42, 223, 130), radius=14, outline=self.accent, width=2)
        self.label(244, 38, m.riot_id, 31, anchor="la", limit=245)
        self.label(244, 76, m.thisChampName, 19, self.accent, "la", limit=330)

        games = p["games"]
        history = f"{games} partie{'s' if games > 1 else ''}" if games else "Aucun historique"
        if games and p["mvp"] > 0:
            history += f"  •  {p['mvp']:.1f} MVP"
        self.label(244, 105, history, 18, self.muted, "la")
        if games:
            self.label(244, 128, f"{p['kills']:.1f} / {p['deaths']:.1f} / {p['assists']:.1f}", 17, anchor="la")
        for x, name, value, color in (
            (645, "Win rate", f"{p['winrate']:.0f}%", t.winrate(p["winrate"], games)),
            (765, "KDA", f"{p['kda']:.2f}", t.kda(p["kda"]) if t.custom else t.text),
        ):
            self.box((x-55, 37, x+55, 136), card, radius=12)
            self.label(x, 72, value if games else "—", 27, readable(color, card))
            self.label(x, 106, name, 15, readable(t.muted, card))

        self.icon("player_tier", 873, 31)
        tier = str(m.thisTier or "").strip().title()
        self.label(1000, 40, f"{tier} {m.thisRank}".strip() if tier else "Non classé", 28, anchor="la")
        self.label(1000, 77, f"{m.thisLP} LP ({dif_lp})", 20, self.muted, "la")
        wins, losses = _as_int(m.thisVictory), _as_int(m.thisLoose)
        rate = round(100 * wins / max(1, wins + losses))
        self.label(1000, 108, f"{wins}W {losses}L  ({rate}%)", 18, self.muted, "la")

        self.label(1408, 38, f"Niveau {m.level_summoner}", 25, anchor="la")
        self.label(1408, 76, f"Victoires 24h : {daily[0]}", 18, self.muted, "la")
        self.label(1408, 104, f"Défaites 24h : {daily[1]}", 18, self.muted, "la")
        self.box((1562, 55, 1678, 121), card, radius=11)
        self.label(1620, 72, "LP 24h", 14, readable(t.muted, card))
        net = daily[2]
        color = t.positive if net > 0 else t.negative if net < 0 else t.muted
        self.label(1620, 100, f"{net:+d} LP" if net else "0 LP", 21, readable(color, card))
        self.box((1690, 37, 1874, 137), card, t.ally, radius=13)
        self.label(1782, 54, "MVP SCORE", 16, readable(t.ally, card))
        self.label(1782, 88, f"{self.score:.1f}", 34, readable(t.text, card))
        self.label(1782, 119, f"#{self.rank} sur 10", 15, readable(t.muted, card))

    def result(self):
        m, t = self.match, self.theme
        self.box((24, 164, 466, 250))
        won = m.thisWinBool
        defeat = t.negative if t.custom else t.enemy
        color = readable(t.positive if won else defeat, t.panel)
        mark = Image.new("RGBA", (192, 192))
        pen = ImageDraw.Draw(mark)
        pen.ellipse((6, 6, 186, 186), fill=mix(t.panel, color, .12), outline=color, width=8)
        if won:
            pen.line([(49, 94), (82, 126), (145, 60)], fill=color, width=13, joint="curve")
        else:
            pen.line((58, 58, 134, 134), fill=color, width=12)
            pen.line((58, 134, 134, 58), fill=color, width=12)
        _paste_with_alpha(self.canvas, mark.resize((48, 48), Image.Resampling.LANCZOS), (41, 183))
        self.label(100, 197, "VICTOIRE" if won else "DÉFAITE", 21, color, "lm", bold=True)
        self.label(100, 222, "Équipe alliée", 15, self.muted, "lm")
        self.divider(222, 179, 235)
        for x, name, value in (
            (274, "Durée", _format_duration(game_minutes(m))),
            (352, "Kills", m.thisTeamKills),
            (423, "Morts", getattr(m, "thisTeamDeaths", sum(m.thisDeathsListe[:5]))),
        ):
            self.label(x, 197, value, 23)
            self.label(x, 223, name, 15, self.muted)

    def performance(self):
        m, t, p = self.match, self.theme, self.profile
        self.box((478, 164, 1896, 250), mix(t.panel, t.ally, .05), mix(t.panel, t.ally, .65))
        for j, height in enumerate((8, 13, 19)):
            x = 506 + j * 8
            self.draw.rounded_rectangle((x, 193-height, x+5, 193), radius=1, fill=self.accent)
        self.label(539, 184, "PERFORMANCE INDIVIDUELLE", 18, self.accent, "lm", bold=True)
        self.label(595, 220, f"{self.score:.1f} / 10".replace(".", ","), 31, bold=True)
        self.divider(694, 204, 236)
        place = "1ᵉʳ" if self.rank == 1 else f"{self.rank}ᵉ"
        self.label(779, 220, f"{place} sur 10", 20)
        self.divider(858, 176, 238)
        self.label(883, 205, "PARTIE", 17, anchor="lm")
        champions = (getattr(m, "current_champ_list", None) or {}).get("data", {})
        name = champions.get(m.thisChampName, {}).get("name", m.thisChampName)
        self.label(883, 232, f"MOYENNE SUR {name.upper()}", 14, self.muted, "lm", limit=208)

        columns = (
            ("KDA", "kda", m.thisKDAListe),
            ("KILLS", "kills", m.thisKillsListe),
            ("MORTS", "deaths", m.thisDeathsListe),
            ("ASSISTS", "assists", m.thisAssistsListe),
        )
        for j, (title, key, values) in enumerate(columns):
            x = 1199 + j * 199
            self.divider(x - 99, 176, 238)
            self.label(x, 180, title, 15)
            value, mean, direction, good = _comparison(
                _as_float(values[self.player_index]), p[key] if p["games"] else None, key
            )
            self.label(x-10 if direction else x, 205, value, 24, bold=True)
            self.label(x, 232, mean, 18, self.muted)
            if direction:
                dx = x + 7 + round(self.draw.textlength(value, font=_bold(24)) / 2)
                color = readable(t.positive if good else t.negative, t.panel)
                self.draw.polygon(((dx, 205-6*direction), (dx-7, 205+5*direction),
                                   (dx+7, 205+5*direction)), fill=color)

    def objectives(self):
        t = self.theme
        self.box((24, 260, 1896, 316), radius=12)
        pairs = _objective_pairs(self.match)
        dragons = _team_dragon_types(self.match)[:4]
        for j, (asset, key, title, _) in enumerate(OBJECTIVES):
            x = MARGIN + round((WIDTH-2*MARGIN) * j / len(OBJECTIVES))
            if j:
                self.divider(x, 269, 307)
            self.icon("obj_" + asset, x+20, 266)
            badges = key == "dragon" and dragons
            self.label(x+77, 278 if badges else 288, title, 17, anchor="lm")
            if badges:
                for n, kind in enumerate(dragons):
                    _paste_with_alpha(self.canvas, _dragon_badge(kind, 16), (x+78+n*19, 291))
            allied, enemy = pairs[j]
            self.label(x+188, 288, allied, 22, self.accent, "rm", bold=True)
            self.label(x+201, 288, "/", 18, self.muted)
            self.label(x+214, 288, enemy, 22, readable(t.enemy, t.panel), "lm", bold=True)

    def team(self, y, ally):
        t, m = self.theme, self.match
        start = 0 if ally else 5
        accent = t.ally if ally else t.enemy
        header, heading = t.team_banner(ally)
        base = (7, 30, 57) if ally else (45, 15, 28)
        stripe = (12, 38, 67) if ally else (53, 20, 32)
        if t.custom:
            base, stripe = t.background, t.panel
        self.box((24, y, 1896, y+310), base, accent)
        self.draw.rounded_rectangle((25, y+1, 1895, y+44), radius=14, fill=header)
        self.draw.rectangle((25, y+15, 1895, y+44), fill=header)
        heading = readable(heading, header)
        self.label(43, y+12, "ÉQUIPE ALLIÉE" if ally else "ÉQUIPE ADVERSE", 20, heading, "la")
        tier, division = _team_average_rank(m, start, ally)
        self.icon(f"tier_name_{tier}", 236, y+8, 28, 0)
        self.label(272, y+23, _format_average_rank(tier, division), 15,
                   heading if t.custom else self.text, "lm")
        for x, title in ((558, "MVP"), (706, "K / D / A"), (827, "KDA"), (928, "KP"),
                         (1030, "CS"), (1125, "VISION"), (1255, "DMG (PART)"),
                         (1405, "TANK TOTAL (RÉDUIT)"), (1684, "ITEMS")):
            self.label(x, y+14, title, 14, heading if t.custom else self.muted, "ma")

        indices = range(start, min(start + 5, m.nb_joueur))
        cs = [m.thisMinionListe[i] + m.thisJungleMonsterKilledListe[i] for i in indices]
        kp = [m.thisKPListe[i] for i in indices]
        vision = [m.thisVisionListe[i] for i in indices]
        damage = [m.thisDamageListe[i] for i in indices]
        max_damage = max(m.thisDamageListe, default=0) or 1
        for row, i in enumerate(indices):
            cy = y + 71 + row * 52
            bg = stripe if row % 2 else base
            if row % 2:
                self.draw.rectangle((25, cy-26, 1895, cy+26), fill=bg)
            if i == self.player_index:
                bg = t.player
                self.box((28, cy-24, 1892, cy+24), bg, accent, radius=9)
            text = readable(t.text, bg)
            muted = readable(t.muted, bg)
            pos, neg = readable(t.positive, bg), readable(t.negative, bg)

            def metric(values):
                if values[row] == max(values):
                    return pos
                return neg if values[row] == min(values) else text

            self.icon(f"champ_{i}", 43, cy-21, 42, 8)
            draw_duo(self.canvas, m, i, cy)
            if ally:
                diff = _gold_diff_for_index(m, i)
                self.label(119, cy, _format_signed_gold(diff), 16, pos if diff > 0 else neg if diff < 0 else muted)
            name = _safe_get(m.thisRiotIdListe, i, "") or _safe_get(m.thisPseudoListe, i, "Inconnu")
            name_x = 158 if ally else 101
            badge = draw_profile_badge(self.draw, m, i, cy, bg)
            self.label(name_x, cy-2, name, 18 if ally else 19,
                       readable(accent, bg) if i == self.player_index else text, "lm",
                       limit=264-name_x if badge else (160 if ally else 205))
            self.icon(f"tier_{i}", 329, cy-16, 32, 6)
            self.label(368, cy-1, _participant_rank_text(m, i), 14, muted, "lm", limit=103)
            self.label(486, cy, m.thisLevelListe[i], 19, text)
            rank = _get_rank(m, i)
            grade_color = readable(t.grade(rank), bg)
            self.box((540, cy-16, 576, cy+16), mix(bg, grade_color, .09), grade_color, radius=8)
            self.label(558, cy, _grade_from_rank(rank), 18, grade_color)
            self.label(585, cy+1, f"#{rank}", 12, muted, "lm")
            for x, value, color in ((655, m.thisKillsListe[i], pos), (680, "/", muted),
                                    (705, m.thisDeathsListe[i], neg), (730, "/", muted),
                                    (758, m.thisAssistsListe[i], text)):
                self.label(x, cy, value, 17 if value == "/" else 19, color)
            kda = m.thisKDAListe[i]
            self.label(827, cy, f"{kda:.2f}", 18, readable(t.kda(kda), bg))
            self.label(928, cy-8, f"{kp[row]:.0f}%", 16, metric(kp))
            self.label(1030, cy, cs[row], 18, metric(cs))
            self.label(1125, cy, vision[row], 18, metric(vision))
            share = m.thisDamageRatioListe[i]
            self.label(1255, cy-8, f"{_format_compact(damage[row])} ({share:.0%})", 16, metric(damage))
            for x, width, ratio in ((928, 35, kp[row]/100), (1255, 57, damage[row]/max_damage)):
                _draw_progress_bar(self.draw, (x-width, cy+10, x+width, cy+15), ratio,
                                   readable(accent, bg), track=mix(bg, text, .16))
            reduced = m.thisDamageSelfMitigatedListe[i]
            tank = m.thisDamageTakenListe[i] + reduced
            self.label(1405, cy, f"{_format_compact(tank)} ({_format_compact(reduced)})", 15, text)
            slots = [j for j, item in enumerate(m.allitems[i][:6]) if _as_int(item) > 0]
            for j in range(6):
                x = 1540 + 47*j
                if j < len(slots):
                    self.icon(f"item_{i}_{slots[j]}", x, cy-19, 38)
                else:
                    self.box((x, cy-19, x+38, cy+19), t.background, t.border, radius=5)

        _draw_pro_logos(self.canvas, self.draw, self.assets, indices, y, heading if t.custom else self.muted)

    def footer(self):
        t = self.theme
        totals = [_team_totals(self.match, start) for start in (0, 5)]
        fields = (("OR", "gold"), ("DÉGÂTS INFLIGÉS", "damage"), ("VISION", "vision"),
                  ("PARTICIPATION", "kp"), ("DÉGÂTS ABSORBÉS", "tank"))
        panel = t.panel if t.custom else (12, 29, 49)
        for j, (name, key) in enumerate(fields):
            x = MARGIN + 376*j
            self.box((x, 966, x+364, 1060), panel)
            self.label(x+18, 987, name, 15, self.muted, "lm")
            maximum = max(1, totals[0][key], totals[1][key])
            for side, color in enumerate((t.ally, t.enemy)):
                value = totals[side][key]
                cy = 1014 + 28*side
                color = readable(color, panel)
                label = f"{value:.0f}%" if key == "kp" else _format_compact(value)
                self.label(x+18, cy, label, 19, color, "lm")
                _draw_progress_bar(self.draw, (x+105, cy-5, x+346, cy+2), value/maximum,
                                   color, track=mix(panel, self.text, .15))


async def build_modern2027_recap(match, dif_lp=0) -> Image.Image:
    theme = await load_theme(match)
    profile = _get_player_summary(match)
    assets = await _preload_assets(match)
    page = _Recap(match, assets, theme, profile)
    page.header(_get_daily_stats(match), dif_lp)
    page.result()
    page.performance()
    page.objectives()
    page.team(326, ally=True)
    page.team(646, ally=False)
    page.footer()
    return page.canvas
