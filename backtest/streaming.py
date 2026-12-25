"""Is it better to spread pickups over the week? Replays four ways to spend the same adds.

    uv run python backtest/streaming.py --save streaming
    uv run python backtest/streaming.py --load streaming

Every way starts from the same roster on the first day of a past matchup, and may make as many moves as the app plans
at once. The schedule is chosen that day, from what was known then. A later pickup fails if another team really owned
the player by then, and the rest of the week is planned again without them. Takes about 15 minutes for eight seasons,
so --save keeps the results and --load reports them again.
"""

import argparse
import itertools
import json
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass

from fantasy_basketball_mcp.constants import PICKUP_GAIN_KEPT, WORTHWHILE_PICKUP_GAIN
from fantasy_basketball_mcp.gameplan import MAX_PLANNED_ADDS
from fantasy_basketball_mcp.projection import PlayerOutlook
from fantasy_basketball_mcp.ranking import plan_moves, rank_pickups, swap_in
from fantasy_basketball_mcp.schedule import (
    Forecast,
    Schedule,
    Way,
    add_moves,
    added,
    only,
    roster_of,
    start_schedule,
)
from fantasy_basketball_mcp.strategy import classify
from history import DATA, MEASURED_ON, chosen_seasons, league, seasons_option
from pickups import Situation, situations
from replay import FIRST_MATCHUP, WORKERS, margin_of_error

APP = "app's plan"
DAY_ONE, ONE_SPOT, ANY = "all on day one", "one spot reused", "any day, any spot"
WAYS: dict[str, Way] = {DAY_ONE: "day_one", ONE_SPOT: "one_spot", ANY: "any_day"}
Gain = tuple[float, float]  # wins, categories


@dataclass(frozen=True)
class Result:
    moves: int
    late_moves: int  # made after the first day
    dropped: int  # players on the first day's roster who were let go
    failed: int  # planned pickups another team got to first
    promised: float  # simulated win chance gained by the first schedule, before shrinking
    real: Gain  # planning again after a failure
    never_replanned: Gain
    if_none_failed: Gain


@dataclass(frozen=True)
class Trial:
    key: str  # the same for both teams, whose results are related
    season: int
    win_chance: float
    first_move: Gain  # the app's best single pickup
    ways: dict[str, Result]


def play_out(
    schedule: Schedule,
    candidates: Sequence[PlayerOutlook],
    forecast: Forecast,
    way: Way,
    taken: Callable[[int, int], bool],
) -> tuple[Schedule, int]:
    """What happens if the rest of the week is planned again whenever a pickup fails. Also counts the failures."""
    failures = 0
    while failed := [day for player, day in added(schedule) if taken(player.player_id, day)]:
        today = min(failed)
        failures += failed.count(today)
        made = only(schedule, lambda p, day, today=today: day <= today and not taken(p.player_id, day))
        left = [c for c in candidates if not taken(c.player_id, today)]
        schedule, _ = add_moves(made, left, forecast, way, today, MAX_PLANNED_ADDS)
    return schedule, failures


def owned_by_others(season: int, team: int, days: Collection[int]) -> dict[int, frozenset[int]]:
    lineups = league(season).lineups
    return {
        d: frozenset(pid for t, roster in lineups.get(d, {}).items() if t != team for pid, _ in roster)
        for d in days
    }


def try_ways(now: Situation, taken: Callable[[int, int], bool]) -> Trial | None:
    """None for a week that is nearly decided, where the app gives other advice."""
    before = now.week.odds(now.roster).win_share
    if classify(before) in ("safe_win", "long_shot"):
        return None
    stay, end, first_day = now.result(now.roster), now.days[-1] + 1, now.days[0]

    def gained(players: Sequence[PlayerOutlook]) -> Gain:
        wins, categories = now.result(players)
        return wins - stay[0], categories - stay[1]

    ranked = rank_pickups(now.roster, now.candidates, now.week, len(now.roster))
    moves = plan_moves(now.roster, ranked, now.week, len(now.roster), (), MAX_PLANNED_ADDS)
    after = tuple(now.roster)
    for move in moves:
        after = swap_in(after, move)
    real = gained(after)
    promised = moves[-1].after.win_share - before if moves else 0.0
    ways = {APP: Result(len(moves), 0, len(moves), 0, promised, real, real, real)}
    forecast = Forecast(now.week)
    start = start_schedule(now.roster, first_day)
    for name, way in WAYS.items():
        schedule, promised = add_moves(start, now.candidates, forecast, way, first_day, MAX_PLANNED_ADDS)
        happened, failed = play_out(schedule, now.candidates, forecast, way, taken)
        never = only(schedule, lambda p, day: not taken(p.player_id, day))
        ways[name] = Result(
            moves=len(added(happened)),
            late_moves=sum(day > first_day for _, day in added(happened)),
            dropped=sum(len(spot) > 1 for spot in happened),
            failed=failed,
            promised=promised,
            real=gained(roster_of(happened, end)),
            never_replanned=gained(roster_of(never, end)),
            if_none_failed=gained(roster_of(schedule, end)),
        )
    first = gained(swap_in(now.roster, ranked[0])) if moves else (0.0, 0.0)
    return Trial(now.key, now.season, before, first, ways)


def replay_ways(season: int, matchup: int) -> list[Trial]:
    trials = []
    for now in situations(season, matchup):
        if now.when != "full week":
            continue
        others = owned_by_others(season, now.team, now.days)
        trials.append(try_ways(now, lambda pid, day, others=others: pid in others[day]))
    return [t for t in trials if t]


def show(name: str, trials: Sequence[Trial], value: Callable[[Trial], Gain]) -> None:
    if not trials:
        print(f"  {name:42} none")
        return
    wins, cats = (margin_of_error([(t.key, value(t)[i]) for t in trials]) for i in (0, 1))
    print(
        f"  {name:42}{len(trials):6}   wins {wins[0]:+.1%} ±{wins[1]:.1%}   categories {cats[0]:+.2f} ±{cats[1]:.2f}"
    )


def beyond(way: str, other: str = APP, kind: str = "real") -> Callable[[Trial], Gain]:
    def difference(trial: Trial) -> Gain:
        a, b = getattr(trial.ways[way], kind), getattr(trial.ways[other], kind)
        return a[0] - b[0], a[1] - b[1]

    return difference


def report(trials: Sequence[Trial]) -> None:
    ways = (APP, DAY_ONE, ONE_SPOT, ANY)
    active = [t for t in trials if any(r.moves for r in t.ways.values())]
    print(f"{len(active)} close weeks with a move to make, of {len(trials)}. ± is the 95% margin.")
    print("\nReal gain, against making no move")
    show("best single pickup", active, lambda t: t.first_move)
    for way in ways:
        show(way, active, lambda t, w=way: t.ways[w].real)
    print("\nTHE QUESTION: real gain beyond the app's plan")
    for way in ways[1:]:
        show(way, active, beyond(way))
    show(f"{ANY}, minus {DAY_ONE}", active, beyond(ANY, DAY_ONE))
    for name, wanted in (("settings measured here", True), ("other seasons", False)):
        group = [t for t in active if (t.season in MEASURED_ON) == wanted]
        for way in (ONE_SPOT, ANY):
            show(f"  {way}, {name}", group, beyond(way))
    for title, kind in (
        ("If nobody planned again after a failure", "never_replanned"),
        ("If no pickup had failed", "if_none_failed"),
    ):
        print(f"\n{title}, beyond the app's plan")
        for way in (ONE_SPOT, ANY):
            show(way, active, beyond(way, kind=kind))
    bar = WORTHWHILE_PICKUP_GAIN
    print(f"\nWeeks where the extra simulated gain clears the {bar:.0%} bar")
    for way in (ONE_SPOT, ANY):
        clear = [t for t in active if t.ways[way].promised - t.ways[APP].promised >= bar]
        show(way, clear, beyond(way))
    print(f"\nPer week{'':25}moves   after day one   roster players dropped   failed   promised   real share")
    for way in ways:
        rows = [t.ways[way] for t in active]
        promised = sum(r.promised for r in rows)
        kept = f"{sum(r.real[0] for r in rows) / promised:.2f}" if promised else "n/a"
        n = len(rows) or 1
        print(
            f"  {way:30}{sum(r.moves for r in rows) / n:6.2f}{sum(r.late_moves for r in rows) / n:16.2f}"
            f"{sum(r.dropped for r in rows) / n:25.2f}{sum(r.failed for r in rows) / n:9.2f}"
            f"{promised / n:11.1%}{kept:>13}"
        )
    print(f"  (the app assumes a real share of {PICKUP_GAIN_KEPT:.2f})")


def load(name: str) -> list[Trial]:
    saved = DATA / f"{name}.json"
    if not saved.exists():
        raise SystemExit(f"No saved results named {name!r}.")
    rows = json.loads(saved.read_text(encoding="utf-8"))
    return [Trial(**{**row, "ways": {w: Result(**r) for w, r in row["ways"].items()}}) for row in rows]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--save", metavar="NAME", help="Keep the results to report again later.")
    parser.add_argument("--load", metavar="NAME", help="Report saved results instead of replaying.")
    seasons_option(parser)
    args = parser.parse_args()
    if args.load:
        report(load(args.load))
        return
    jobs = [
        (s, mp)
        for s in chosen_seasons("league", args.seasons)
        for mp in league(s).matchup_days
        if mp >= FIRST_MATCHUP
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        trials = list(itertools.chain.from_iterable(pool.map(replay_ways, *zip(*jobs, strict=True))))
    if args.save:
        (DATA / f"{args.save}.json").write_text(json.dumps([asdict(t) for t in trials]), encoding="utf-8")
    report(trials)


if __name__ == "__main__":
    main()
