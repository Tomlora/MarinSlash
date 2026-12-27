"""Catalogue français et images de Data Dragon. Aucun jeton Riot n'est transmis au CDN."""

import asyncio
from collections import OrderedDict
import re
from time import monotonic

import aiohttp

from .tft_stats import label

CDN = "https://ddragon.leagueoflegends.com"
# Repères pour les parties dont game_version vaut « TFT Unreal Version ?.?.?.? ».
ARCHIVES = {16: "16.7.1", 17: "16.14.1", 18: "16.22.1"}
KINDS = ("champion", "item", "trait", "augments")
_FILES = OrderedDict()
_ICONS = OrderedDict()
_ICON = re.compile(r"\d+\.\d+\.\d+/img/(?:profileicon|tft-(?:champion|item|trait))/[\w. -]+\.png")


async def _fetch(session, path, *, image=False):
    """Petit cache mémoire par version. Un CDN indisponible ne doit jamais bloquer le suivi."""
    cache, limit = (_ICONS, 384) if image else (_FILES, 24)
    saved = cache.get(path)
    if saved and saved[0] > monotonic():
        cache.move_to_end(path)
        return saved[1]
    ttl = 3600 if path == "api/versions.json" else 86400
    try:
        async with session.get(f"{CDN}/{path}", timeout=3) as response:
            if response.status != 200:
                return None
            if image:
                value = await response.read()
                if not value.startswith(b"\x89PNG") or len(value) > 1024 * 1024:
                    return None
            else:
                value = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None
    cache[path] = monotonic() + ttl, value
    if len(cache) > limit:
        cache.popitem(last=False)
    return value


async def version(session, game_version, set_id):
    versions = await _fetch(session, "api/versions.json")
    if not isinstance(versions, list):
        versions = []
    versions = [v for v in versions if isinstance(v, str) and re.fullmatch(r"\d+\.\d+\.\d+", v)]
    patch = re.search(r"(?<!\d)(\d{1,2})\.(\d{1,2})(?:\.|\b)", str(game_version))
    if patch:
        prefix = f"{int(patch[1])}.{int(patch[2])}."
        match = next((v for v in versions if v.startswith(prefix)), None)
        if match:
            return match
    return ARCHIVES.get(set_id) or (versions[0] if versions else None)


def index(data, patch, kind):
    """Les clés du JSON historique contiennent parfois un chemin, seul l'id est stable."""
    entries = {}
    if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
        return entries
    for key, entry in data["data"].items():
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
            continue
        icon = None
        image = entry.get("image")
        if isinstance(image, dict) and kind != "augments":
            filename = image.get("icon") or image.get("full")
            path = f"{patch}/img/tft-{kind}/{filename}"
            if _ICON.fullmatch(path):
                icon = path
        item = dict(name=entry["name"].strip(), icon=icon)
        for ref in (entry.get("id"), key):
            if ref:
                entries[str(ref).rsplit("/", 1)[-1].casefold()] = item
    return entries


async def catalog(session, set_id, game_version=None, kinds=KINDS):
    if session is None:
        return {}
    patch = await version(session, game_version, set_id)
    if not patch:
        return {}
    files = await asyncio.gather(*(
        _fetch(session, f"cdn/{patch}/data/fr_FR/tft-{kind}.json") for kind in kinds
    ))
    return {"version": patch, **{k: index(data, patch, k) for k, data in zip(kinds, files)}}


def resolve(catalogue, kind, value):
    identifier = str(value).rsplit("/", 1)[-1].casefold()
    return catalogue.get(kind, {}).get(identifier) or dict(name=label(value), icon=None)


async def images(session, rows, avatar):
    """Uniquement les icônes affichées, une requête par image et six secondes au total."""
    if session is None:
        return {}
    paths = [avatar]
    for row in sorted(rows, key=lambda r: not r["focus"]):
        for unit in row["units"]:
            paths.append(unit["icon"])
            paths.extend(item["icon"] for item in unit["items"])
        paths.extend(trait["icon"] for trait in row["traits"])
    result = {}
    available = asyncio.Semaphore(8)

    async def download(path):
        async with available:
            png = await _fetch(session, f"cdn/{path}", image=True)
            if png:
                result[path] = png

    try:
        await asyncio.wait_for(asyncio.gather(*(
            download(path) for path in dict.fromkeys(paths) if path and _ICON.fullmatch(path)
        )), timeout=6)
    except asyncio.TimeoutError:
        pass
    return result
