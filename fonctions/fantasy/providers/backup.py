"""Calendrier public LoL Esports. Seuls les objets JSON des matchs sont lus."""

from __future__ import annotations

import json
import re
from datetime import datetime

import aiohttp

from ..locks import YEAR
from .base import ProviderMatch


def parse_events(html, competitions):
    allowed = {c.value.lower(): c for c in competitions}
    rows = {}
    decoder = json.JSONDecoder()
    for hit in re.finditer(r'\{\s*"__typename"\s*:\s*"EventMatch"', html):
        try:
            event, _ = decoder.raw_decode(html, hit.start())
            code = allowed.get(event["league"]["slug"].lower())
            tournament = event["tournament"]["name"]
            if not code or re.search("promotion|qualifier|relegation|nexus tour", tournament, re.I):
                continue
            at = datetime.fromisoformat(event["startTime"].replace("Z", "+00:00"))
            status = {
                "unstarted": "scheduled",
                "inProgress": "live",
                "completed": "completed",
                "canceled": "cancelled",
            }.get(event["state"])
            if not at.tzinfo or at.year != YEAR or not status:
                continue
            a, b = event["matchTeams"]
            key = "riot:" + str(event["id"])
            rows[key] = ProviderMatch(
                key,
                code,
                tournament,
                at,
                a["name"],
                b["name"],
                status,
                int(event["match"]["strategy"]["count"]),
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return list(rows.values())


async def backup_schedule(competitions):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as client:
        async with client.get(
            "https://lolesports.com/en-US/schedule",
            params={"leagues": ",".join(sorted(c.value.lower() for c in competitions))},
            raise_for_status=True,
        ) as response:
            return parse_events(await response.text(), competitions)
