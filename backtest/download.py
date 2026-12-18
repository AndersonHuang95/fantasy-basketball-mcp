"""Step 1: save past seasons to backtest/data.

    uv run python backtest/download.py 2024 2025 2026

NBA game logs are public. League history uses the login saved by
`fantasy-basketball-mcp setup`; it is sent only to ESPN and never written here.
Only team ids are kept, not team or owner names.
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from fantasy_basketball_mcp import config
from fantasy_basketball_mcp.season import SeasonCalendar
from history import CATEGORY_IDS, DATA, STAT_IDS

API = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/fba/seasons"
PLAYERS, PAGE = 450, 75  # most-owned players, and how many ESPN returns at once
WORKERS = 4  # be gentle with ESPN
GAMES_PLAYED, MINUTES_FALLBACK = "42", "28"


def get(
    path: str, cookies: dict[str, str] | None = None, headers: dict[str, str] | None = None, **params: Any
) -> Any:
    for attempt in range(3):
        response = requests.get(f"{API}/{path}", params=params, cookies=cookies, headers=headers, timeout=25)
        if response.ok:
            return response.json()
        time.sleep(1 + attempt)
    raise SystemExit(f"ESPN answered {response.status_code} for {path}.")


def box(stats: dict[str, float], games: float = 1) -> dict[str, float]:
    line = {name: (stats.get(key) or 0.0) / games for name, key in STAT_IDS.items()}
    return line | {"MIN": line["MIN"] or (stats.get(MINUTES_FALLBACK) or 0.0) / games}


def player_page(season: int, offset: int) -> list[dict[str, Any]]:
    wanted = {
        "players": {
            "limit": PAGE,
            "offset": offset,
            "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
            "filterStatsForTopScoringPeriodIds": {
                "value": 200,
                "additionalValue": [f"00{season}", f"10{season}"],
            },
        }
    }
    page = get(
        f"{season}/segments/0/leaguedefaults/1",
        headers={"x-fantasy-filter": json.dumps(wanted)},
        view="kona_player_info",
    )
    return [entry["player"] for entry in page["players"]]


def compact_player(player: dict[str, Any], season: int) -> dict[str, Any]:
    stats = [s for s in player["stats"] if s["seasonId"] == season]
    # statSourceId 0 = what happened, 1 = projected; statSplitTypeId 5 = one game, 0 = season.
    games = [s for s in stats if s["statSourceId"] == 0 and s["statSplitTypeId"] == 5]
    projection = next((s["stats"] for s in stats if s["statSourceId"] == 1 and s["statSplitTypeId"] == 0), {})
    expected_games = projection.get(GAMES_PLAYED)
    return {
        "slots": player["eligibleSlots"],
        "projected": box(projection, expected_games) if expected_games else None,
        "games": [[s["scoringPeriodId"], box(s["stats"])] for s in games],
    }


def download_players(season: int) -> dict[str, Any]:
    with ThreadPoolExecutor(WORKERS) as pool:
        pages = pool.map(lambda offset: player_page(season, offset), range(0, PLAYERS, PAGE))
        return {str(p["id"]): compact_player(p, season) for page in pages for p in page}


def calendar(season: int, matchup_weeks: dict[str, list[int]], final_day: int) -> SeasonCalendar:
    game_times: dict[int, list[int]] = {}
    for team in get(str(season), view="proTeamSchedules_wl")["settings"]["proTeams"]:
        for day, games in (team.get("proGamesByScoringPeriod") or {}).items():
            game_times.setdefault(int(day), []).extend(g["date"] for g in games)
    return SeasonCalendar.from_schedule(
        game_times, {int(k): tuple(v) for k, v in matchup_weeks.items()}, final_day
    )


def download_league(season: int) -> dict[str, Any]:
    settings = config.load()
    cookies = (
        {"espn_s2": settings.espn_s2, "SWID": settings.swid} if settings.espn_s2 and settings.swid else None
    )
    path = f"{season}/segments/0/leagues/{settings.league_id}"
    raw = get(path, cookies, view=["mSettings", "mMatchup", "mMatchupScore", "mStatus"])
    schedule = raw["settings"]["scheduleSettings"]
    days = calendar(season, schedule["matchupPeriods"], raw["status"]["finalScoringPeriod"])
    # Playoff lineups do not line up with the published weeks, so they are left out.
    regular = range(1, schedule["matchupPeriodCount"] + 1)
    matchup_days = {mp: list(days.days_in_matchup(mp)) for mp in regular}
    scored = {str(item["statId"]) for item in raw["settings"]["scoringSettings"]["scoringItems"]}

    def lineups(day: int) -> tuple[int, dict[int, list[list[int]]]]:
        teams = get(path, cookies, view="mRoster", scoringPeriodId=day)["teams"]
        return day, {
            t["id"]: [[e["playerId"], e["lineupSlotId"]] for e in t["roster"]["entries"]] for t in teams
        }

    with ThreadPoolExecutor(WORKERS) as pool:
        by_day = dict(pool.map(lineups, (d for week in matchup_days.values() for d in week)))
    slots = raw["settings"]["rosterSettings"]["lineupSlotCounts"]
    return {
        "slot_counts": {slot: n for slot, n in slots.items() if n and slot not in ("12", "13")},
        "categories": [c for c, stat_id in CATEGORY_IDS.items() if stat_id in scored],
        "matchup_days": matchup_days,
        "matchups": [
            {"matchup": m["matchupPeriodId"], "teams": [_side(m["home"]), _side(m["away"])]}
            for m in raw["schedule"]
            if m["matchupPeriodId"] in regular and "home" in m and "away" in m
        ],
        "lineups": by_day,
    }


def _side(side: dict[str, Any]) -> dict[str, Any]:
    scores = side["cumulativeScore"].get("scoreByStat") or {}
    final = {c: scores[stat_id]["score"] for c, stat_id in CATEGORY_IDS.items() if stat_id in scores}
    return {"team": side["teamId"], "final": final}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("seasons", type=int, nargs="+", help="Year each season ENDS, e.g. 2026 for 2025-26.")
    DATA.mkdir(exist_ok=True)
    for season in parser.parse_args().seasons:
        for kind, download in (("players", download_players), ("league", download_league)):
            path = DATA / f"{kind}-{season}.json"
            if path.exists():
                print(f"{path.name}: already here. Delete it to download again.")
                continue
            path.write_text(json.dumps(download(season)), encoding="utf-8")
            print(f"{path.name}: saved")


if __name__ == "__main__":
    main()
