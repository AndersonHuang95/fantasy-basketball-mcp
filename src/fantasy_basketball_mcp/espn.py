"""Fetching a league from ESPN and caching it."""

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from types import SimpleNamespace
from typing import Any

import requests
from espn_api.basketball import League
from espn_api.basketball.constant import POSITION_MAP, STATS_MAP
from espn_api.requests import espn_requests
from espn_api.requests.espn_requests import ESPNAccessDenied, ESPNInvalidLeague, ESPNUnknownError

from .config import SETUP_HINT, Config, load
from .constants import (
    BENCH_SLOT,
    CATEGORIES,
    IR_SLOT,
    NON_STARTING_SLOTS,
)
from .espn_types import EspnLeague, ProSchedule
from .injuries import InjuryReport, fetch_injuries
from .season import MatchupPeriod, ScoringPeriod, SeasonCalendar
from .waivers import Waiver, fetch_waivers

log = logging.getLogger("fantasy-basketball-mcp")

# espn-api calls requests.get with no timeout, so a stalled connection would
# hang every tool. Give that module (only) a version that gives up.
REQUEST_TIMEOUT_SECONDS = 20
espn_requests.requests = SimpleNamespace(get=partial(requests.get, timeout=REQUEST_TIMEOUT_SECONDS))


class LeagueError(RuntimeError):
    """ESPN could not serve the league; the message is safe to show the user."""


@dataclass(frozen=True)
class LeagueData:
    """A fetched league, with the settings and calendar the projections need."""

    league: EspnLeague
    config: Config
    slot_counts: Mapping[str, int]  # starting slots only
    roster_spots: int  # starting + bench, excluding injured reserve
    ir_spots: int
    categories: tuple[str, ...]
    unsupported_categories: tuple[str, ...]
    calendar: SeasonCalendar
    injuries: Mapping[int, InjuryReport] | None = None  # by player id; None if unavailable
    waivers: Mapping[int, Waiver] | None = None  # by player id; None if unavailable


def fetch_league(config: Config) -> LeagueData:
    """Load a league, translating failures into messages users can act on."""
    try:
        league = League(
            league_id=config.league_id, year=config.year, espn_s2=config.espn_s2, swid=config.swid
        )
        # espn-api attaches a stdout log handler; stdout is the MCP channel.
        logging.getLogger("nba league").handlers.clear()
        raw = league.espn_request.league_get(params={"view": "mSettings"})
    except ESPNAccessDenied as exc:
        raise LeagueError(
            f"ESPN denied access. This league is private and needs a current ESPN login. {SETUP_HINT}"
        ) from exc
    except ESPNInvalidLeague as exc:
        raise LeagueError(
            f"ESPN has no league {config.league_id} for the {config.year} season. Check the league id."
        ) from exc
    except ESPNUnknownError as exc:
        raise LeagueError(f"ESPN returned an unexpected error: {exc}") from exc
    except requests.RequestException as exc:
        raise LeagueError("Could not reach ESPN. Check your connection and try again.") from exc
    try:
        return build_league_data(league, config, raw["settings"], fetch_injuries(), fetch_waivers(league))
    except ValueError as exc:
        raise LeagueError(str(exc)) from exc


def build_league_data(
    league: EspnLeague,
    config: Config,
    settings: Mapping[str, Any],
    injuries: Mapping[int, InjuryReport] | None = None,
    waivers: Mapping[int, Waiver] | None = None,
) -> LeagueData:
    counts = {
        POSITION_MAP.get(int(slot), ""): int(count)
        for slot, count in settings["rosterSettings"]["lineupSlotCounts"].items()
        if int(count) > 0
    }
    starting = {name: n for name, n in counts.items() if name not in NON_STARTING_SLOTS}
    scored = {
        STATS_MAP.get(str(item["statId"]), str(item["statId"]))
        for item in settings.get("scoringSettings", {}).get("scoringItems", [])
    }
    schedule = settings["scheduleSettings"]["matchupPeriods"]
    return LeagueData(
        league=league,
        config=config,
        slot_counts=starting,
        roster_spots=sum(starting.values()) + counts.get(BENCH_SLOT, 0),
        ir_spots=counts.get(IR_SLOT, 0),
        categories=tuple(c for c in CATEGORIES if c in scored) or CATEGORIES,
        unsupported_categories=tuple(sorted(scored - set(CATEGORIES))),
        calendar=SeasonCalendar.from_schedule(
            _game_times(league.pro_schedule),
            {MatchupPeriod(int(k)): tuple(int(w) for w in weeks) for k, weeks in schedule.items()},
            league.finalScoringPeriod,
        ),
        injuries=injuries,
        waivers=waivers,
    )


def _game_times(pro_schedule: ProSchedule) -> dict[ScoringPeriod, list[int]]:
    times: dict[ScoringPeriod, list[int]] = {}
    for games_by_period in pro_schedule.values():
        for period, games in games_by_period.items():
            times.setdefault(ScoringPeriod(int(period)), []).extend(g["date"] for g in games)
    return times


class LeagueCache:
    """Reuses a fetched league briefly, since one question triggers many calls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entry: tuple[float, Config, LeagueData] | None = None

    def get(self) -> LeagueData:
        with self._lock:
            now = time.monotonic()
            if self._entry:
                fetched_at, cached_config, data = self._entry
                if now - fetched_at < cached_config.cache_seconds:
                    return data
            config = load()  # only on a miss: this may read the OS keychain
            log.info("Fetching league from ESPN (season %s)", config.year)
            data = fetch_league(config)
            self._entry = (now, config, data)
            return data
