"""ESPN's written news on a player, and the player card it belongs to.

The projections cannot read. A story such as "his role is too small to matter" is often the best reason
to ignore a number, so the tools hand the LLM the latest one for every player they recommend.
"""

import datetime as dt
import logging
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests
from espn_api.basketball.player import Player
from espn_api.requests.espn_requests import ESPNAccessDenied, ESPNInvalidLeague, ESPNUnknownError

from .espn import LeagueData
from .espn_types import EspnPlayer
from .season import now_eastern

log = logging.getLogger("fantasy-basketball-mcp")

WRITTEN = "Rotowire"  # the rest of the feed is mostly video clips
MAX_AGE_DAYS = 14
MAX_STORY = 400
MAX_PLAYERS = 20
PARALLEL_REQUESTS = 6
SECONDS_PER_DAY = 86_400
# ESPN's prefixes for the last 7, 15 and 30 days. A player card has them only if asked.
RECENT_WINDOWS = ("01", "02", "03")
FETCH_ERRORS = (requests.RequestException, ESPNAccessDenied, ESPNInvalidLeague, ESPNUnknownError, ValueError)


def fetch_player(data: LeagueData, player_id: int) -> EspnPlayer | None:
    """One player's card with every stat window and news. espn-api's ``player_info`` leaves out recent windows."""
    league, year = data.league, data.config.year
    recent = [f"{prefix}{year}" for prefix in RECENT_WINDOWS]
    cards = league.espn_request.get_player_card([player_id], league.finalScoringPeriod, recent)["players"]
    if not cards:
        return None
    player: EspnPlayer = Player(cards[0], year, news=league.espn_request.get_player_news(player_id))
    return player


def attach_news(
    data: LeagueData, result: Mapping[str, Any], names: Iterable[str], now: dt.datetime | None = None
) -> dict[str, Any]:
    """``result`` plus the latest written news on each player named. Never raises over missing news."""
    ids = _ids(data)
    wanted = [name for name in dict.fromkeys(names) if name in ids][:MAX_PLAYERS]
    now = now or now_eastern()
    with ThreadPoolExecutor(PARALLEL_REQUESTS) as pool:
        feeds = dict(zip(wanted, pool.map(lambda name: _fetch_feed(data, ids[name]), wanted), strict=True))
    latest = {name: _latest(feed, now) for name, feed in feeds.items() if feed is not None}
    quiet = [name for name, item in latest.items() if not item]
    failed = [name for name, feed in feeds.items() if feed is None]
    return {
        **result,
        "player_news": {name: item for name, item in latest.items() if item},
        **({"no_recent_news": quiet} if quiet else {}),
        **({"news_unavailable": failed} if failed else {}),
    }


def _ids(data: LeagueData) -> dict[str, int]:
    """Player ids by name. Rostered players win when two share a name."""
    rostered = {p.name: p.playerId for team in data.league.teams for p in team.roster}
    return {k: v for k, v in data.league.player_map.items() if isinstance(k, str)} | rostered


def _fetch_feed(data: LeagueData, player_id: int) -> list[Mapping[str, Any]] | None:
    """The player's news, newest first, or None if ESPN did not answer."""
    try:
        payload = data.league.espn_request.get_player_news(player_id)
    except FETCH_ERRORS as exc:
        log.warning("ESPN news unavailable for one player (%s)", type(exc).__name__)
        return None
    return list((payload.get("news") or {}).get("feed") or [])


def _latest(feed: Iterable[Mapping[str, Any]], now: dt.datetime) -> dict[str, Any] | None:
    written = [
        (published, item)
        for item in feed
        if item.get("type") == WRITTEN and (published := _time(item.get("published")))
    ]
    if not written:
        return None
    published, item = max(written, key=lambda pair: pair[0])
    days_old = (now - published).total_seconds() / SECONDS_PER_DAY
    if days_old > MAX_AGE_DAYS:
        return None
    return {
        "published": item["published"],
        "days_old": round(max(days_old, 0.0), 1),
        "headline": item.get("headline") or "",
        "story": (item.get("story") or "")[:MAX_STORY],
    }


def _time(raw: Any) -> dt.datetime | None:
    try:
        time = dt.datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return time if time.tzinfo else time.replace(tzinfo=dt.UTC)
