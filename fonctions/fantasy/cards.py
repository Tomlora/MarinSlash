"""Cartes Discord calculées en mémoire à partir des données Fantasy."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from .service import FantasyServiceError

FONT = Path(__file__).resolve().parents[2] / "utils" / "font"
INK = "#0C1126"
MINT = "#63F3CE"
VIOLET = "#B6A1FF"
WHITE = "#F5F7FF"
MUTED = "#A9B6D7"
PANEL = "#1B2544"
CODES = {"LEC": MINT, "LFL": VIOLET, "LCS": "#FFD48E"}


@lru_cache(maxsize=24)
def font(size, bold=True):
    return ImageFont.truetype(str(FONT / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


class Card:
    def __init__(self, title, subtitle, badge, height):
        self.img = Image.new("RGB", (1120, height), INK)
        d = self.draw = ImageDraw.Draw(self.img)
        for y in range(196):
            d.line((0, y, 1120, y), fill=(34 - y // 9, 39 - y // 9, 82 - y // 5))
        for i in range(12):
            x = 660 + i * 44
            d.line((x, 0, x - 125, 175), fill="#303961", width=2)
        for i in range(3):
            x = 44 + i * 15
            d.polygon([(x, 48), (x + 10, 27), (x + 19, 27), (x + 9, 48)], fill=MINT)
        self.label(108, 38, "MARIN   /   FANTASY   2027", 18, MINT)
        self.label(44, 100, title, 50, WHITE, 750)
        self.label(46, 156, subtitle, 22, MUTED, 840, bold=False)
        d.rounded_rectangle((837, 70, 1076, 127), radius=28, fill=MINT)
        self.label(956, 98, badge, 23, INK, 210, "mm")
        d.line((44, height - 61, 1076, height - 61), fill="#324064", width=2)
        self.label(44, height - 31, "LFL    /    LEC    /    LCS", 17, MUTED)
        self.label(1076, height - 31, "LEAGUE  OF  LEGENDS", 17, MUTED, 360, "rm")

    def label(self, x, y, value, size, color=WHITE, width=700, anchor="lm", bold=True):
        text = " ".join(str(value).split())[:100]
        f = font(size, bold)
        if self.draw.textlength(text, font=f) > width:
            while text and self.draw.textlength(text + "…", font=f) > width:
                text = text[:-1]
            text += "…"
        self.draw.text((x, y), text, font=f, fill=color, anchor=anchor)

    def png(self):
        buffer = BytesIO()
        self.img.save(buffer, "PNG")
        return buffer.getvalue()


def composition(title, user, assets, badge="COMPOSITION"):
    c = Card(title, user, badge, 872)
    order = ["TOP", "JUNGLE", "MID", "ADC", "SUPPORT", "TEAM", "BENCH"]
    c.label(44, 213, "TITULAIRES   +   ÉQUIPE", 18, MINT)
    has_scores = any("score" in a for a in assets)
    for i, a in enumerate(sorted(assets, key=lambda a: order.index(a["slot"]))):
        color = CODES.get(a["code"], MUTED)
        if i < 6:
            y = 269 + i * 64
            c.draw.rounded_rectangle((44, y - 28, 1076, y + 28), radius=12, fill=PANEL)
            c.draw.rounded_rectangle((57, y - 16, 62, y + 16), radius=2, fill=color)
            c.label(86, y, "ÉQUIPE" if i == 5 else a["slot"], 18, MUTED, 145)
            c.label(245, y, a["name"], 26, WHITE, 518)
            c.label(803 if has_scores else 980, y, a["code"], 21, color)
            if has_scores:
                c.label(1050, y, f"{a['score']:.2f} pts", 21, WHITE, 170, "rm")
        else:
            x = 44 + (i - 6) * 348
            c.draw.rounded_rectangle((x, 687, x + 336, 782), radius=14, fill="#212543")
            c.label(x + 19, 714, f"{a['role']}   /   {a['code']}", 17, color)
            c.label(x + 19, 751, a["name"], 24, WHITE, 298)
    c.label(44, 657, "BANC   /   3 REMPLAÇANTS", 18, VIOLET)
    return c.png()


def results(board, n, names):
    if not 1 <= n <= len(board.rounds):
        raise FantasyServiceError("Aucune journée disponible à ce numéro.")
    week, duels = board.rounds[n - 1]
    y = 250
    h = 348 + len(duels) * 105
    c = Card(
        board.name, "Résultats validés" if week.closed else "Résultats provisoires", f"JOURNÉE  {n:02}", h
    )
    for pair in duels:
        c.draw.rounded_rectangle((44, y - 45, 1076, y + 45), radius=16, fill=PANEL)
        if len(pair) == 1:
            u, score = pair[0]
            c.label(72, y, names[u], 25, WHITE, 366)
            c.label(560, y, f"{score:.2f}", 31, MUTED, 196, "mm")
            c.label(1046, y, "EXEMPT", 20, VIOLET, 340, "rm")
        else:
            c.label(560, y, "VS", 18, MUTED, 60, "mm")
            for side, (u, score) in enumerate(pair):
                win = score > pair[1 - side][1]
                color = MINT if win else WHITE
                c.label(1046 if side else 72, y, names[u], 25, color, 290, "rm" if side else "lm")
                c.label(599 if side else 521, y, f"{score:.2f}", 34, color, 155, "lm" if side else "rm")
                if win:
                    x = 1064 if side else 50
                    c.draw.rounded_rectangle((x, y - 24, x + 5, y + 24), radius=2, fill=MINT)
        y += 105
    mvp = max(
        (
            a
            for group in week.data.values()
            for a in group
            if a["slot"] not in ("TEAM", "BENCH") and a["games"]
        ),
        key=lambda a: a["score"],
        default=None,
    )
    c.label(44, y - 7, "MVP" if mvp else "STATS", 19, MINT)
    c.label(
        141, y - 7, f"{mvp['name']}   /   {mvp['score']:.2f} pts" if mvp else "En attente des manches", 24
    )
    return c.png()


def names_for(bot, guild, board):
    names = {}
    for i, user in enumerate(board.users.values(), 1):
        member = bot.cache.get_member(guild, user)
        names[user] = member.display_name if member else f"Manager {i} · {str(user)[-4:]}"
    return names


def lineup_assets(lineup):
    return [
        dict(
            name=e.player.handle if e.player else e.team.name,
            slot=e.slot.value,
            role=e.player.role.value if e.player else "TEAM",
            code=(e.player or e.team).competition.value,
        )
        for e in lineup.entries
    ]
