"""Logos LoL Esports et LoLPros locaux, préparés par scripts/build_pro_team_logos.py."""

import csv
import logging
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

IMG = Path(__file__).resolve().parents[2] / "img"
TILE = 80
log = logging.getLogger(__name__)


def _key(name):
    if not isinstance(name, str):
        return ""
    return "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if c.isalnum())


@lru_cache(maxsize=2)
def _catalog(size: int) -> dict[str, Image.Image]:
    """Les fonds opaques sont choisis par logo, indépendamment du thème du compte."""
    logos = {}
    try:
        with Image.open(IMG / "pro_teams.png") as sheet, (IMG / "pro_teams.csv").open(
            encoding="utf-8", newline=""
        ) as file:
            if sheet.mode != "RGBA" or sheet.width % TILE or sheet.height % TILE:
                raise ValueError("Format de la planche de logos incorrect")
            for team in csv.DictReader(file):
                row, col = divmod(int(team["tile"]), sheet.width // TILE)
                x, y = col * TILE, row * TILE
                badge = sheet.crop((x, y, x + TILE, y + TILE))
                if not badge.getbbox():
                    continue
                badge = badge.resize((size, size), Image.Resampling.LANCZOS)
                for name in [team["name"], *(team["aliases"] or "").split("|")]:
                    if key := _key(name):
                        if key in logos and logos[key] is not badge:
                            raise ValueError(f"Alias d'équipe ambigu : {name}")
                        logos[key] = badge
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        log.warning("Logos des équipes pro indisponibles", exc_info=True)
        return {}
    return logos


def pro_team_logos(match, size: int) -> dict[int, Image.Image]:
    """Correspondance exacte uniquement, pour ne pas confondre équipe première et académie."""
    teams = getattr(match, "pro_teams", {})
    if getattr(match, "thisQ", None) != "RANKED" or not teams:
        return {}
    logos = _catalog(size)
    return {i: logos[key] for i, name in teams.items() if (key := _key(name)) in logos}


@lru_cache(maxsize=4)
def _twitch(size: int) -> Image.Image:
    """Glitch sur fond opaque. Tracé de https://github.com/simple-icons/simple-icons/blob/develop/icons/twitch.svg"""
    badge = Image.new("RGBA", (160, 160))
    draw = ImageDraw.Draw(badge)
    purple = "#9146FF"
    draw.rounded_rectangle((0, 0, 159, 159), radius=36, fill=purple)
    # Grille de 56 unités, marge de 12 unités.
    def polygon(points, color):
        draw.polygon([(24 + 2*x, 24 + 2*y) for x, y in points], fill=color)

    polygon([(14, 0), (4, 10), (4, 46), (16, 46), (16, 56), (26, 46),
             (34, 46), (52, 28), (52, 0)], "white")
    polygon([(48, 26), (40, 34), (32, 34), (25, 41), (25, 34),
             (16, 34), (16, 4), (48, 4)], purple)
    for x in (27, 38):
        polygon([(x, 11), (x+4, 11), (x+4, 23), (x, 23)], "white")
    return badge.resize((size, size), Image.Resampling.LANCZOS)


def player_logos(match, size: int) -> dict[int, Image.Image]:
    """Un seul emplacement par ligne, même pour les streamers en équipe."""
    logos = pro_team_logos(match, size)
    if getattr(match, "thisQ", None) != "RANKED":
        return logos
    for i in getattr(match, "streamers", ()):
        if i not in logos:
            logos[i] = _twitch(size)
            continue
        # Le format historique ne dispose que de 64 px après le dernier objet.
        pair = Image.new("RGBA", (64, 30))
        pair.alpha_composite(logos[i].resize((30, 30), Image.Resampling.LANCZOS))
        pair.alpha_composite(_twitch(30), (34, 0))
        logos[i] = pair
    return logos
