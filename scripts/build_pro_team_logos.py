"""Reconstruit img/pro_teams.png avec les logos LoL Esports et LoLPros.

Ajouter une ligne dans img/pro_teams.csv avec un numéro de case libre, le nom
de l'équipe, ses alias séparés par |, le fond (dark ou light) et le nom du
fichier sur static.lolesports.com/teams/. Pour une vignette media.lolpros.gg/teams/,
préfixer le chemin relatif par lolpros/. Depuis la racine du dépôt, exécuter

    python scripts/build_pro_team_logos.py

L'argument facultatif --source désigne un dossier de vignettes déjà téléchargées.
"""

import argparse
import csv
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from PIL import Image, ImageDraw, ImageOps

IMG = Path(__file__).resolve().parents[1] / "img"
SIZE = 80
COLUMNS = 12
BACKGROUNDS = {"dark": "#0b1628", "light": "#f4f7fb"}


def logo_url(filename):
    if filename.startswith("lolpros/"):
        path = filename.removeprefix("lolpros/")
        if not re.fullmatch(r"[a-z0-9-]+/[0-9]+/192\.webp", path):
            raise ValueError(f"Chemin LoLPros incorrect : {filename}")
        return "https://media.lolpros.gg/teams/" + path
    if not re.fullmatch(r"[\w.-]+\.(?:png|webp)", filename, re.IGNORECASE):
        raise ValueError(f"Nom de fichier Riot incorrect : {filename}")
    original = quote("http://static.lolesports.com/teams/" + filename, safe="")
    return f"https://am-a.akamaihd.net/image?resize=128:&f={original}"


def load_logo(filename, source):
    url = logo_url(filename)
    if source:
        with Image.open(source / filename) as logo:
            return logo.convert("RGBA")
    with urlopen(url, timeout=15) as response:
        return Image.open(BytesIO(response.read())).convert("RGBA")


def build(source=None):
    with (IMG / "pro_teams.csv").open(encoding="utf-8", newline="") as file:
        teams = list(csv.DictReader(file))
    rows = max(int(team["tile"]) for team in teams) // COLUMNS + 1
    sheet = Image.new("RGBA", (COLUMNS * SIZE, rows * SIZE))
    for team in teams:
        logo = load_logo(team["file"], source)
        if not logo.getbbox():
            raise ValueError(f"Logo vide pour {team['name']}")
        logo = ImageOps.contain(logo.crop(logo.getbbox()), (64, 64), Image.Resampling.LANCZOS)
        badge = Image.new("RGBA", (SIZE, SIZE))
        ImageDraw.Draw(badge).rounded_rectangle(
            (0, 0, SIZE - 1, SIZE - 1), radius=20, fill=BACKGROUNDS[team["background"]],
            outline="#72839a", width=2,
        )
        badge.alpha_composite(logo, ((SIZE - logo.width) // 2, (SIZE - logo.height) // 2))
        row, col = divmod(int(team["tile"]), COLUMNS)
        sheet.paste(badge, (col * SIZE, row * SIZE))
    sheet.save(IMG / "pro_teams.png", optimize=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    build(parser.parse_args().source)
