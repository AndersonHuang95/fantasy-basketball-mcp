"""Step 3: forecast past matchups with the app's real code, then compare with who won.

    uv run python backtest/replay.py --save before
    (change something in src/)
    uv run python backtest/replay.py --against before

Each forecast sees only what had happened by that day.
"""

import argparse
import itertools
import json
import math
import os
import random
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean, pstdev
from typing import Any

from fantasy_basketball_mcp.constants import HIGH_CONFIDENCE_WIDTH, LOWER_IS_BETTER, MEDIUM_CONFIDENCE_WIDTH
from fantasy_basketball_mcp.projection import PlayerOutlook, TeamProjection, project_team, to_components
from fantasy_basketball_mcp.simulation import matchup_odds, sample_weeks, win_probability_range
from fantasy_basketball_mcp.valuation import Baseline
from history import (
    DATA,
    IR_SLOT,
    MEASURED_ON,
    Box,
    add_up,
    average,
    chosen_seasons,
    known_rates,
    league,
    missed_in_a_row,
    players,
    scored,
    seasons_option,
)

FIRST_MATCHUP = 4  # before this, averages are mostly ESPN's projection
LATE_DAYS = 3
WORKERS = max(1, (os.cpu_count() or 2) // 2)  # leave the computer usable
SIMULATIONS = 2000
# Past injury reports are not available, so a run of missed games stands in for "out".
LOOKS_INJURED = 3
BENCHED = 100.0  # subtracted from their value, so a healthy player starts ahead of them
Result = dict[str, Any]


def outlooks(season: int, team: int, days: list[int], baseline: Baseline) -> list[PlayerOutlook]:
    result = []
    for pid, slot in league(season).lineups[days[0]].get(team, []):
        player = players(season).get(pid)
        rates = known_rates(player, days[0]) if player and slot != IR_SLOT else None
        if not player or not rates:
            continue
        missed = missed_in_a_row(player, days[0])
        result.append(
            PlayerOutlook(
                player_id=pid,
                name=str(pid),
                slots=player.slots,
                components=to_components(rates),
                value=baseline.total(rates) - BENCHED * (missed >= LOOKS_INJURED),
                # The schedule was public in advance, so knowing it is not cheating.
                game_periods=frozenset(d for d in days if d in player.games),
                missed_games=missed,
            )
        )
    return result


def league_baseline(season: int, today: int) -> Baseline:
    rostered = [pid for roster in league(season).lineups[today].values() for pid, _ in roster]
    rates = [known_rates(players(season)[pid], today) for pid in rostered if pid in players(season)]
    return Baseline.from_population([r for r in rates if r], league(season).categories)


def spreadsheet_total(season: int, team: int, days: list[int], banked: Box) -> Box:
    """What a careful manager could do by hand: score so far, plus season average times games left."""
    boxes = [banked]
    for pid, slot in league(season).lineups[days[0]].get(team, []):
        player = players(season).get(pid)
        if not player or slot == IR_SLOT or missed_in_a_row(player, days[0]) >= LOOKS_INJURED:
            continue
        played = [box for day, box in player.games.items() if day < days[0] and box["MIN"] > 0]
        if usual := average(played) or player.projected:
            boxes += [usual] * sum(day in player.games for day in days)
    return add_up(boxes)


def categories_ahead(mine: Box, theirs: Box, categories: tuple[str, ...]) -> int:
    lead = 0
    for cat in categories:
        if round(mine[cat] - theirs[cat], 6):
            lead += 1 if (mine[cat] > theirs[cat]) != (cat in LOWER_IS_BETTER) else -1
    return lead


def outcome(mine: dict[str, float], theirs: dict[str, float], categories: tuple[str, ...]) -> float:
    """1 for a win, 0.5 for a tie, 0 for a loss."""
    margin = categories_ahead(mine, theirs, categories)
    return (margin > 0) + (margin == 0) / 2


def replay_matchup(season: int, matchup: int) -> list[Result]:
    past = league(season)
    all_days = past.matchup_days[matchup]
    baselines = {start: league_baseline(season, start) for start in {all_days[0], all_days[-LATE_DAYS]}}
    results = []
    for game in (m for m in past.matchups if m["matchup"] == matchup):
        teams = [side["team"] for side in game["teams"]]
        won = outcome(game["teams"][0]["final"], game["teams"][1]["final"], past.categories)
        for when, days in (("full week", all_days), (f"{LATE_DAYS} days left", all_days[-LATE_DAYS:])):
            already = [d for d in all_days if d < days[0]]
            banked = [scored(season, t, already) for t in teams]
            plain = [
                project_team(outlooks(season, t, days, baselines[days[0]]), past.slot_counts, days)
                for t in teams
            ]
            projected = [p.with_pickups(len(days)) for p in plain]
            samples = [
                sample_weeks(p, f"team-{t}", b, SIMULATIONS)
                for p, t, b in zip(projected, teams, banked, strict=True)
            ]
            low, high = win_probability_range(
                *projected, *banked, past.categories, seed=f"{season}-{matchup}-{teams[0]}"
            )
            results.append(
                {
                    "key": f"{season}-{matchup}-{teams[0]}",
                    "season": season,
                    "when": when,
                    "spreadsheet": categories_ahead(
                        *(spreadsheet_total(season, t, days, b) for t, b in zip(teams, banked, strict=True)),
                        past.categories,
                    ),
                    "forecast": matchup_odds(*samples, past.categories).win_share,
                    "won": won,
                    "width": high - low,
                    "points_projected": sum(_points(p) for p in plain),
                    "points_scored": sum(scored(season, t, days)["PTS"] for t in teams),
                }
            )
    return results


def _points(team: TeamProjection) -> float:
    return 2 * team.mean["2PM"] + 3 * team.mean["3PM"] + team.mean["FTM"]


def rebuilt_share(season: int) -> float:
    """Share of final scores our data reproduces. Well below 1 means the data is wrong."""
    past = league(season)
    checks = []
    for game in past.matchups:
        for side in game["teams"]:
            ours = scored(season, side["team"], past.matchup_days[game["matchup"]])
            checks.append(all(abs(ours[cat] - value) < 0.002 for cat, value in side["final"].items()))
    return fmean(checks)


def error(results: list[Result]) -> float:
    return fmean((r["forecast"] - r["won"]) ** 2 for r in results)


def report(results: list[Result]) -> None:
    print("Error is the average squared miss. Always saying 50% scores 0.25.\n")
    for when, group in _by_horizon(results).items():
        extra = sum(r["points_scored"] for r in group) / sum(r["points_projected"] for r in group) - 1
        favorite, won = _favorites(group)
        print(
            f"{when:12} {len(group)} forecasts, error {error(group):.4f}. "
            f"Favorites given {favorite:.0%} won {won:.0%}. Points vs projection before pickups: {extra:+.1%}"
        )
    print("\nFavorite's chance   forecasts   average   won")
    for low in (0.5, 0.6, 0.7, 0.8, 0.9):
        band = [r for r in results if low <= max(r["forecast"], 1 - r["forecast"]) < low + 0.1 + (low == 0.9)]
        if band:
            print(f"{low:.0%}+ {len(band):23} {_favorites(band)[0]:9.0%} {_favorites(band)[1]:5.0%}")
    print("\nConfidence   forecasts   error")
    for name, low, high in (
        ("high", -1.0, HIGH_CONFIDENCE_WIDTH),
        ("medium", HIGH_CONFIDENCE_WIDTH, MEDIUM_CONFIDENCE_WIDTH),
        ("low", MEDIUM_CONFIDENCE_WIDTH, 1.0),
    ):
        band = [r for r in results if low < r["width"] <= high]
        if band:
            print(f"{name:10} {len(band):11} {error(band):7.3f}")


def spreadsheet_forecasts(results: list[Result]) -> list[Result]:
    """Turns the spreadsheet's category lead into a chance, using how such leads turned out in OTHER seasons."""
    forecasts = []
    for season in sorted({r["season"] for r in results}):
        others = [r for r in results if r["season"] != season]
        steepness = min((step / 20 for step in range(41)), key=_miss_with(others))
        forecasts += [
            {**r, "forecast": _chance(r["spreadsheet"], steepness)} for r in results if r["season"] == season
        ]
    return forecasts


def _chance(lead: int, steepness: float) -> float:
    return 1 / (1 + math.exp(-steepness * lead))


def _miss_with(results: list[Result]) -> Callable[[float], float]:
    return lambda steepness: fmean((_chance(r["spreadsheet"], steepness) - r["won"]) ** 2 for r in results)


def report_against_spreadsheet(results: list[Result]) -> None:
    """Split by whether the app's settings were measured on those seasons."""
    if len({r["season"] for r in results}) < 2:
        return
    print("\nError against a spreadsheet (season average x games left, plus the score so far)")
    print(f"{'':32}{'matchups':>9}{'app':>8}{'sheet':>8}   app minus sheet")
    for when, group in _by_horizon(results).items():
        sheet = {r["key"]: r for r in spreadsheet_forecasts(group)}
        for name, rows in (
            ("all", group),
            ("settings measured here", [r for r in group if r["season"] in MEASURED_ON]),
            ("other seasons", [r for r in group if r["season"] not in MEASURED_ON]),
        ):
            if rows:
                theirs = [sheet[r["key"]] for r in rows]
                change, margin = margin_of_error(
                    [(r["key"], error([r]) - error([t])) for r, t in zip(rows, theirs, strict=True)]
                )
                print(
                    f"{when:12}{name:22}{len(rows):7}{error(rows):8.4f}{error(theirs):8.4f}   "
                    f"{change:+.4f} ±{margin:.4f}"
                )


def _by_horizon(results: list[Result]) -> dict[str, list[Result]]:
    return {
        when: [r for r in results if r["when"] == when] for when in dict.fromkeys(r["when"] for r in results)
    }


def _favorites(results: list[Result]) -> tuple[float, float]:
    """Average chance given to the favorite, and how often the favorite won."""
    sides = [
        (r["forecast"], r["won"]) if r["forecast"] >= 0.5 else (1 - r["forecast"], 1 - r["won"])
        for r in results
    ]
    return fmean(f for f, _ in sides), fmean(w for _, w in sides)


def margin_of_error(values: Sequence[tuple[str, float]]) -> tuple[float, float]:
    """Average and 95% margin. Values with the same key are related, so they are resampled together."""
    groups: dict[str, list[float]] = defaultdict(list)
    for key, value in values:
        groups[key].append(value)
    sums = [(sum(group), len(group)) for group in groups.values()]
    rng = random.Random(0)  # noqa: S311 - resampling, not cryptography
    averages = []
    for _ in range(1000):
        sample = rng.choices(sums, k=len(sums))
        averages.append(sum(total for total, _ in sample) / sum(n for _, n in sample))
    return fmean(value for _, value in values), 1.96 * pstdev(averages)


def compare(new: list[Result], old: list[Result], name: str) -> None:
    """Is the change better, or could it be luck? Resamples matchups to find out."""
    print(f"\nChange in error against {name!r} (negative is better)")
    previous = {(r["key"], r["when"]): r for r in old}
    if previous.keys() != {(r["key"], r["when"]) for r in new}:
        raise SystemExit("Those results cover different matchups, so they cannot be compared.")
    rng = random.Random(0)  # noqa: S311 - resampling, not cryptography
    for when, group in _by_horizon(new).items():
        changes = [error([r]) - error([previous[r["key"], when]]) for r in group]
        resampled = sorted(fmean(rng.choices(changes, k=len(changes))) for _ in range(2000))
        low, high = resampled[50], resampled[-51]
        answer = "better" if high < 0 else "worse" if low > 0 else "too close to call"
        print(f"{when:12} {fmean(changes):+.4f}, 95% range {low:+.4f} to {high:+.4f}: {answer}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--save", metavar="NAME", help="Keep the results to compare with later.")
    parser.add_argument("--against", metavar="NAME", help="Compare with results saved earlier.")
    seasons_option(parser)
    args = parser.parse_args()
    seasons = chosen_seasons("league", args.seasons)
    for season in seasons:
        print(
            f"{season}: {rebuilt_share(season):.0%} of final scores rebuilt exactly from the downloaded data"
        )
    jobs = [(s, mp) for s in seasons for mp in league(s).matchup_days if mp >= FIRST_MATCHUP]
    with ProcessPoolExecutor(WORKERS) as pool:
        results = list(itertools.chain.from_iterable(pool.map(replay_matchup, *zip(*jobs, strict=True))))
    report(results)
    report_against_spreadsheet(results)
    if args.against:
        saved = DATA / f"replay-{args.against}.json"
        if not saved.exists():
            raise SystemExit(f"No saved results named {args.against!r}.")
        compare(results, json.loads(saved.read_text(encoding="utf-8")), args.against)
    if args.save:
        (DATA / f"replay-{args.save}.json").write_text(json.dumps(results), encoding="utf-8")


if __name__ == "__main__":
    main()
