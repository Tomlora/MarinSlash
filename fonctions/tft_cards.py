"""Cartes TFT en mémoire. Le récap en attente ne contient que les données d'affichage."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .tft_stats import label

FONT = Path(__file__).resolve().parents[1] / "utils" / "font"
BG = "#0C1421"
INK = "#F4F7FF"
FADE = "#A5BACB"
BLUE = "#68DFC9"
GOLD = "#FFD278"
ACCENT = "#FF9D85"
PANEL = "#162437"
LINE = "#294054"
WIDTH = 1300


def lobby(participants, player, trait_names, names):
    rows = []
    for p in participants:
        focus = p.get("puuid") == player.tft_puuid
        name = player.name if focus else names.get(p.get("puuid"))
        traits = sorted((t for t in (p.get("traits") or []) if t.get("tier_current", 0) > 0),
                        key=lambda t: (-t["num_units"], -t["tier_current"], t["name"]))
        units = sorted(p.get("units") or [], key=lambda u: (-u.get("tier", 1), -u.get("rarity", 0)))
        pieces = []
        gear = []
        for u in units:
            unit = label(u.get("character_id", "Unité"))
            pieces.append([unit, min(4, max(1, int(u.get("tier", 1))))])
            items = u.get("itemNames") or u.get("items") or []
            if focus and items:
                gear.append([unit, " · ".join(label(i) for i in items)])
        rows.append(dict(
            focus=focus, name=name or f"Joueur {p['placement']}", top=p["placement"],
            damage=p.get("total_damage_to_players", "—"), level=p.get("level", "—"), units=pieces,
            traits=[f"{t['num_units']} {trait_names.get(t['name']) or label(t['name'])}" for t in traits],
            gear=gear, augments=[label(a) for a in (p.get("augments") or [])] if focus else [],
        ))
    return sorted(rows, key=lambda row: row["top"])


@lru_cache(maxsize=32)
def font(size, bold=True):
    return ImageFont.truetype(str(FONT / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


class Card:
    def __init__(self, height, title, caption, badge, context):
        self.image = Image.new("RGB", (WIDTH, height), BG)
        d = self.d = ImageDraw.Draw(self.image)
        for y in range(168):
            d.line((0, y, WIDTH, y), fill=(18-y//26, 51-y//6, 65-y//5))
        for x in range(828, 1460, 68):
            d.polygon([(x, -2), (x+32, 34), (x, 70), (x-32, 34)], outline="#224459", width=2)
        for x in (47, 68, 89):
            d.polygon([(x, 27), (x+9, 37), (x, 47), (x-9, 37)], fill=GOLD if x == 68 else BLUE)
        self.text(116, 37, "MARIN    /    TEAMFIGHT TACTICS", 17, BLUE)
        self.text(38, 91, title, 48, INK, 925)
        self.text(41, 143, caption, 22, FADE, 1020, bold=False)
        d.rounded_rectangle((1018, 63, 1259, 123), radius=14, fill=BLUE)
        self.text(1138, 93, badge, 25, BG, 218, "mm")
        d.line((40, height-56, 1260, height-56), fill=LINE, width=2)
        self.text(40, height-28, context, 17, FADE, 1170, bold=False)

    def text(self, x, y, value, size, color=INK, width=880, anchor="lm", bold=True):
        s = " ".join(str(value).split())[:256]
        f = font(size, bold)
        if self.d.textlength(s, font=f) > width:
            lo, hi = 0, len(s)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.d.textlength(s[:mid] + "…", font=f) <= width:
                    lo = mid
                else:
                    hi = mid-1
            s = s[:lo] + "…"
        self.d.text((x, y), s, font=f, fill=color, anchor=anchor)

    def png(self):
        buffer = BytesIO()
        self.image.save(buffer, "PNG")
        return buffer.getvalue()


def recap(rows, match_id, set_id, mode, minutes, last_round):
    hero = next(r for r in rows if r["focus"])
    gear = hero["gear"]
    footer = 225 + len(rows)*90
    height = footer + 85 + (46 if gear else 0) + len(gear)*32 + (54 if hero["augments"] else 0)
    c = Card(height, hero["name"], f"Set {set_id}    /    {mode}    /    {minutes} min    /    Manche {last_round}",
             f"TOP   {hero['top']}", f"{match_id}    ·    Unités par nombre d’étoiles    ·    Synergies actives")
    for x, name in ((46, "PLACE"), (142, "JOUEUR"), (430, "PLATEAU"), (1130, "DÉGÂTS")):
        c.text(x, 197, name, 16, FADE)
    for i, row in enumerate(rows):
        y = 266 + i*90
        tone = GOLD if row["top"] == 1 else BLUE if row["top"] <= 4 else FADE
        c.d.rounded_rectangle((39, y-41, 1261, y+41), 12, fill="#173B43" if row["focus"] else PANEL,
                              outline=BLUE if row["focus"] else None, width=2)
        c.text(79, y, row["top"], 34, tone, 65, "mm")
        c.text(141, y-14, row["name"], 23, INK, 270)
        c.text(142, y+16, f"Niveau {row['level']}", 18, tone, 255, bold=False)
        c.text(1205, y, row["damage"], 25, INK, 112, "rm")
        pieces = row["units"]
        text = "   ".join(f"{n} {s}★" for n, s in pieces)
        if c.d.textlength(text, font=font(17)) > 680:
            # Deux lignes identifient les effectifs longs sans couper les dernières unités.
            half = (len(pieces)+1)//2
            for line, subset in enumerate((pieces[:half], pieces[half:])):
                c.text(430, y-23+line*22, "   ".join(f"{n} {s}★" for n, s in subset), 16, INK, 680)
            sy = y+23
        else:
            c.text(430, y-14, text or "—", 17, INK, 680)
            sy = y+16
        c.text(430, sy, "   ·   ".join(row["traits"]) or "—", 17, BLUE, 680, bold=False)
    if gear:
        c.text(44, footer+23, "OBJETS ÉQUIPÉS", 17, GOLD)
        footer += 46
        for unit, names in gear:
            c.text(44, footer+16, unit, 19, INK, 244)
            c.text(300, footer+16, names, 19, FADE, 948, bold=False)
            footer += 32
    if hero["augments"]:
        c.text(44, footer+27, "OPTIMISATIONS", 17, GOLD)
        c.text(300, footer+27, "   ·   ".join(hero["augments"]), 19, INK, 948)
    return c.png()


def progression(name, set_id, mode, placements):
    n = len(placements)
    top4 = sum(v <= 4 for v in placements)
    avg = sum(placements)/n
    c = Card(640, name, f"Set {set_id}    /    {mode}    /    {n} parties    /    Moyenne {avg:.2f}"
             f"    /    {placements.count(1)} top 1", f"TOP 4   {top4/n:.0%}",
             "Placement    /    De la partie la plus ancienne à la plus récente")
    c.d.rounded_rectangle((90, 184, 1260, 383), 12, fill="#113236")
    for p in range(1, 9):
        y = 208 + (p-1)*50
        c.text(57, y, p, 20, BLUE if p<=4 else FADE, 45, "mm")
        c.d.line((96, y, 1250, y), fill=LINE, width=1)
    points = [(675 if n == 1 else 126+i*1098/(n-1), 208+(p-1)*50) for i, p in enumerate(placements)]
    if n > 1:
        c.d.line(points, fill=INK, width=4, joint="curve")
    for p, (x, y) in zip(placements, points):
        color = GOLD if p==1 else BLUE if p<=4 else ACCENT
        c.d.ellipse((x-17, y-17, x+17, y+17), fill=color, outline=BG, width=2)
        c.text(x, y, p, 17, BG, 30, "mm")
    return c.png()
