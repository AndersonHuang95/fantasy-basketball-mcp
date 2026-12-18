"""ESPN's public NBA injury report.

The fantasy API says *that* a player is out but not until when. This separate
endpoint needs no login and gives a date for nearly every player. Treat it as the
earliest plausible return: players with "no timetable" get a date too.

espn-api has ``Player.expected_return_date``, but ESPN leaves it empty in the
roster data this server reads.
"""

import datetime as dt
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import requests

log = logging.getLogger("fantasy-basketball-mcp")

INJURIES_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
TIMEOUT_SECONDS = 10
# The report has no athlete id field; it only appears in the player-card link.
_ATHLETE_ID = re.compile(r"/player/_/id/(\d+)")


@dataclass(frozen=True)
class InjuryReport:
    return_date: dt.date
    comment: str


def fetch_injuries() -> dict[int, InjuryReport] | None:
    """Reports by ESPN player id, or None if the report is unavailable.

    Never raises: projections still work without it, just with cruder guesses.
    """
    try:
        response = requests.get(INJURIES_URL, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return parse_injuries(response.json())
    except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
        log.warning("ESPN injury report unavailable (%s)", type(exc).__name__)
        return None


def parse_injuries(payload: Mapping[str, Any]) -> dict[int, InjuryReport]:
    """Entries without a usable id or date are skipped."""
    reports = {}
    for team in payload.get("injuries", []):
        for entry in team.get("injuries", []):
            player_id = _player_id(entry)
            try:
                return_date = dt.date.fromisoformat((entry.get("details") or {}).get("returnDate") or "")
            except ValueError:
                continue
            if player_id is not None:
                reports[player_id] = InjuryReport(return_date, entry.get("shortComment") or "")
    return reports


def _player_id(entry: Mapping[str, Any]) -> int | None:
    for link in (entry.get("athlete") or {}).get("links", []):
        if match := _ATHLETE_ID.search(link.get("href") or ""):
            return int(match.group(1))
    return None
