"""Who is on waivers, and when they clear.

A dropped player cannot simply be added: teams put in claims, and one of them
gets the player when waivers process. espn-api's ``free_agents`` mixes these
players in with real free agents and drops the status, so we ask ESPN directly.
"""

import datetime as dt
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import requests
from espn_api.requests.espn_requests import ESPNAccessDenied, ESPNInvalidLeague, ESPNUnknownError

from .espn_types import EspnLeague
from .season import NBA_TIMEZONE

log = logging.getLogger("fantasy-basketball-mcp")

WAIVERS_UNKNOWN = "ESPN's waiver status was unavailable, so any free agent named here may be on waivers."
MAX_PLAYERS = 500  # far more than are ever on waivers at once


@dataclass(frozen=True)
class Waiver:
    clears_at: dt.datetime | None  # None if ESPN gave no time


def fetch_waivers(league: EspnLeague) -> dict[int, Waiver] | None:
    """Players on waivers by ESPN id, or None if ESPN did not say.

    Never raises: everything else still works, with a warning in the results.
    """
    wanted = {
        "players": {
            "filterStatus": {"value": ["WAIVERS"]},
            "limit": MAX_PLAYERS,
            "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        }
    }
    try:
        payload = league.espn_request.league_get(
            params={"view": "kona_player_info"}, headers={"x-fantasy-filter": json.dumps(wanted)}
        )
        return parse_waivers(payload)
    except (
        requests.RequestException,
        ESPNAccessDenied,
        ESPNInvalidLeague,
        ESPNUnknownError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        log.warning("ESPN waiver status unavailable (%s)", type(exc).__name__)
        return None


def parse_waivers(payload: Mapping[str, Any]) -> dict[int, Waiver]:
    return {
        int(entry["id"]): Waiver(_eastern(entry.get("waiverProcessDate")))
        for entry in payload["players"]
        if entry.get("status") == "WAIVERS"
    }


def _eastern(epoch_ms: int | None) -> dt.datetime | None:
    return dt.datetime.fromtimestamp(epoch_ms / 1000, tz=NBA_TIMEZONE) if epoch_ms else None
