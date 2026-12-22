"""Logos LoL Esports et LoLPros locaux, préparés par scripts/build_pro_team_logos.py."""

import csv
import logging
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image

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
