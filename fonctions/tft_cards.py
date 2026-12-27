"""Cartes TFT en mémoire. Le récap en attente ne contient que les données d'affichage."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .tft_assets import resolve
from .tft_stats import player_damage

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


def lobby(participants, player, catalogue, names):
    rows = []
    for p in participants:
        focus = p.get("puuid") == player.tft_puuid
        name = player.name if focus else names.get(p.get("puuid"))
        traits = sorted((t for t in (p.get("traits") or []) if t.get("tier_current", 0) > 0),
                        key=lambda t: (-t["num_units"], -t["tier_current"], t["name"]))
        units = sorted(p.get("units") or [], key=lambda u: (-(u.get("tier") or 1), -(u.get("rarity") or 0)))
        pieces = []
        for u in units:
            unit = resolve(catalogue, "champion", u.get("character_id") or "Unité")
            items = u.get("itemNames") or u.get("item_names") or u.get("items") or []
            pieces.append(dict(**unit, tier=min(4, max(1, int(u.get("tier") or 1))),
                               rarity=u.get("rarity"), items=[resolve(catalogue, "item", i) for i in items]))
        rows.append(dict(
            focus=focus, name=name or f"Joueur {p['placement']}", top=p["placement"],
            damage=player_damage(p, participants), level=p.get("level", "—"), units=pieces,
            traits=[dict(**resolve(catalogue, "trait", t["name"]), count=t["num_units"],
                         style=t.get("style", 0)) for t in traits],
            augments=[resolve(catalogue, "augments", a)["name"] for a in (p.get("augments") or [])]
            if focus else [],
        ))
    return sorted(rows, key=lambda row: row["top"])


@lru_cache(maxsize=32)
def font(size, bold=True):
    return ImageFont.truetype(str(FONT / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


class Card:
    def __init__(self, height, context, width=WIDTH):
        self.image = Image.new("RGB", (width, height), BG)
        d = self.d = ImageDraw.Draw(self.image)
        for y in range(168):
            d.line((0, y, width, y), fill=(18-y//26, 51-y//6, 65-y//5))
        for x in range(width-472, width+34, 68):
            d.polygon([(x, -2), (x+32, 34), (x, 70), (x-32, 34)], outline="#224459", width=2)
        d.line((40, height-56, width-40, height-56), fill=LINE, width=2)
        self.text(40, height-28, context, 17, FADE, width-80, bold=False)

    def header(self, title, caption, badge):
        d = self.d
        for x in (47, 68, 89):
            d.polygon([(x, 27), (x+9, 37), (x, 47), (x-9, 37)], fill=GOLD if x == 68 else BLUE)
        self.text(116, 37, "MARIN    /    TEAMFIGHT TACTICS", 17, BLUE)
        self.text(38, 91, title, 48, INK, 925)
        self.text(41, 143, caption, 22, FADE, 1020, bold=False)
        d.rounded_rectangle((1018, 63, 1259, 123), radius=14, fill=BLUE)
        self.text(1138, 93, badge, 25, BG, 218, "mm")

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


TIERS = {"IRON": "Fer", "BRONZE": "Bronze", "SILVER": "Argent", "GOLD": "Or", "PLATINUM": "Platine",
         "EMERALD": "Émeraude", "DIAMOND": "Diamant", "MASTER": "Maître", "GRANDMASTER": "Grand maître",
         "CHALLENGER": "Challenger"}
RARITY = ("#8F9DA8", "#56C693", "#4BB7FF", "#D57EF7", "#FFCA61", "#F98965", "#FFCA61")
MEDALS = ("#637588", "#AA7452", "#A2B5CD", "#F5BE59", "#A799EC", "#70D6DD")


def _icon(c, images, key, cx, cy, size, radius, border, fallback):
    x, y = cx-size//2, cy-size//2
    c.d.rounded_rectangle((x-2, y-2, x+size+1, y+size+1), radius+2, fill=BG, outline=border, width=2)
    if key in images:
        try:
            with Image.open(BytesIO(images[key])) as source:
                if max(source.size) > 2048:
                    raise ValueError("Icône trop grande")
                image = ImageOps.fit(source.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", image.size)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, size-1, size-1), radius, fill=255)
            image.putalpha(Image.composite(image.getchannel("A"), Image.new("L", image.size), mask))
            c.image.paste(image, (x, y), image)
            return
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    c.text(cx, cy, fallback, min(22, max(10, size//5)), INK, size-1, "mm")


def _board(c, images, units, y):
    if not units:
        c.text(353, y, "Plateau indisponible", 17, FADE, bold=False)
        return
    step = min(82, 814//len(units))
    size = min(60, step-8)
    for i, unit in enumerate(units):
        x = 349+step//2+i*step
        rarity = unit["rarity"]
        color = RARITY[rarity] if isinstance(rarity, int) and 0 <= rarity < len(RARITY) else FADE
        _icon(c, images, unit["icon"], x, y-2, size, 8, color, unit["name"])
        stars = "★" * unit["tier"]
        c.text(x, y-43, stars, min(19, step//unit["tier"]), "#FFDB43", step, "mm")
        items = unit["items"]
        for j, item in enumerate(items):
            width = min(26, (step-6)//len(items))
            sx = x+round((j-(len(items)-1)/2)*width)
            _icon(c, images, item["icon"], sx, y+34, width-3, 4, PANEL, item["name"][:2].upper())


def _synergies(c, images, traits, y):
    if not traits:
        c.text(1195, y, "—", 20, FADE)
        return
    if not all(t["icon"] in images for t in traits):
        lines = [f"{t['count']}  {t['name']}" for t in traits]
        if len(lines) > 3:
            lines = ["  ·  ".join(lines[i:i+2]) for i in range(0, len(lines), 2)]
        for i, line in enumerate(lines):
            step = min(30, 104//len(lines))
            c.text(1195, y+round((i-(len(lines)-1)/2)*step), line, min(18, step), BLUE,
                   235, bold=False)
        return
    cols = len(traits) if len(traits) <= 4 else min(4, (len(traits)+1)//2)
    rows = (len(traits)+cols-1)//cols
    step = min(40, 108//rows)
    for n, trait in enumerate(traits):
        x = 1200 + (n % cols)*63
        ty = y + round((n//cols-(rows-1)/2)*step)
        style = trait["style"]
        color = MEDALS[style] if isinstance(style, int) and 0 <= style < len(MEDALS) else MEDALS[0]
        _icon(c, images, trait["icon"], x+6, ty, min(30, step-6), 8, color, "•")
        c.text(x+36, ty, trait["count"], 18, INK, 22, "mm")


def _heading(c, hero, caption, avatar, images, ranking):
    _icon(c, images, avatar, 92, 87, 100, 50, BLUE, hero["name"][:2].upper())
    c.text(169, 39, "MARIN    /    TEAMFIGHT TACTICS", 17, BLUE)
    c.text(166, 84, hero["name"], 43, INK, 555)
    c.text(169, 132, caption, 19, FADE, 570, bold=False)
    tier = ranking.get("tier")
    if tier in TIERS:
        try:
            with Image.open(FONT.parents[1] / "img" / f"{tier}.png") as crest:
                crest = crest.convert("RGBA")
                crest.thumbnail((98, 102), Image.Resampling.LANCZOS)
                c.image.paste(crest, (805-crest.width//2, 87-crest.height//2), crest)
        except OSError:
            pass
    title = ranking["title"]
    size = 27
    while size > 17 and c.d.textlength(title, font=font(size)) > 360:
        size -= 1
    c.text(870, 82, title, size, INK, 360)
    c.text(871, 119, ranking["detail"], 17, FADE, 370, bold=False)
    tone = GOLD if hero["top"] == 1 else BLUE if hero["top"] <= 4 else FADE
    c.d.rounded_rectangle((1261, 49, 1438, 123), radius=16, fill=tone)
    c.text(1350, 86, f"TOP  {hero['top']}", 32, BG, 166, "mm")


def recap(rows, match_id, set_id, mode, minutes, last_round, gold, ranking, avatar=None,
          summary=None, images=None):
    """Les ressources facultatives restent hors du JSON de reprise."""
    images = images or {}
    hero = next(r for r in rows if r["focus"])
    details = []
    for unit in hero["units"]:
        # Si le CDN est en panne, conserver au moins les noms complets de ses propres objets.
        if any(item["icon"] not in images for item in unit["items"]):
            details.append((unit["name"], "   ·   ".join(item["name"] for item in unit["items"])))
    if hero["augments"]:
        details.append(("OPTIMISATIONS", "   ·   ".join(hero["augments"])))
    if summary:
        details.append(("RATTRAPAGE", summary))
    footer = 219 + len(rows)*119
    height = footer + 74 + 52*len(details)
    context = f"{match_id}     ·     Dégâts infligés aux joueurs"
    if all(r["damage"] is None for r in rows):
        context += " indisponibles chez Riot"
    elif any(r["damage"] is None for r in rows):
        context += " disponibles pour une partie du salon uniquement"
    c = Card(height, context, 1480)
    caption = f"Set {set_id}   /   {mode}   /   {minutes} min   /   Manche {last_round}   /   {gold} PO"
    _heading(c, hero, caption, avatar, images, ranking)
    for x, name in ((46, "PLACE"), (132, "JOUEUR"), (354, "PLATEAU"), (1193, "SYNERGIES")):
        c.text(x, 189, name, 16, FADE)
    for i, row in enumerate(rows):
        y = 273+i*119
        tone = GOLD if row["top"] == 1 else BLUE if row["top"] <= 4 else FADE
        c.d.rounded_rectangle((39, y-56, 1441, y+56), 12, fill="#173B43" if row["focus"] else PANEL,
                              outline=BLUE if row["focus"] else None, width=2)
        c.text(79, y, row["top"], 34, tone, 65, "mm")
        c.text(132, y-16, row["name"], 22, INK, 206)
        level = f"Niv. {row['level']}"
        if row["damage"] is not None:
            level += f"  ·  {row['damage']} dégâts"
        c.text(132, y+16, level, 18, tone, 208, bold=False)
        _board(c, images, row["units"], y)
        _synergies(c, images, row["traits"], y)
    for title, detail in details:
        c.text(44, footer+26, title, 17, GOLD, 200)
        c.text(255, footer+26, detail, 19, INK, 1170)
        footer += 52
    return c.png()


def progression(name, set_id, mode, placements):
    n = len(placements)
    top4 = sum(v <= 4 for v in placements)
    avg = sum(placements)/n
    c = Card(640, "Placement    /    De la partie la plus ancienne à la plus récente")
    c.header(name, f"Set {set_id}    /    {mode}    /    {n} parties    /    Moyenne {avg:.2f}"
             f"    /    {placements.count(1)} top 1", f"TOP 4   {top4/n:.0%}")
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
