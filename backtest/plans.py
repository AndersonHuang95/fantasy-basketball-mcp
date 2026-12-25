"""Do several pickups together help? Replays the app's whole plan in past matchups.

    uv run python backtest/plans.py --save plans
    uv run python backtest/plans.py --load plans

Makes the plan one move at a time, scoring each step with what the players really did. Takes about ten minutes
for eight seasons, so --save keeps the results and --load reports them again. Assumes every claim succeeds and
that all moves are made at once, as the app does.
"""

import argparse
import itertools
import json
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass

from fantasy_basketball_mcp.constants import PICKUP_GAIN_KEPT, WORTHWHILE_PICKUP_GAIN
from fantasy_basketball_mcp.gameplan import MAX_PLANNED_ADDS
from fantasy_basketball_mcp.ranking import plan_moves, rank_pickups, swap_in
from fantasy_basketball_mcp.strategy import classify
from history import DATA, MEASURED_ON, chosen_seasons, league, seasons_option
from pickups import Situation, situations
from replay import FIRST_MATCHUP, WORKERS, margin_of_error

Gain = tuple[float, float]  # wins, categories
NOTHING: Gain = (0.0, 0.0)


@dataclass(frozen=True)
class PlanTrial:
    """One team's plan. Entry i of each list is the total after i + 1 moves, against making none."""

    key: str
    when: str
    season: int
    win_chance: float  # before any move
    promised: list[float]  # simulated, before shrinking
    real: list[Gain]
    hottest: Gain  # as many adds, spent on the hottest players

    @property
    def moves(self) -> int:
        return len(self.promised)

    @property
    def first(self) -> float:
        return self.promised[0] if self.promised else 0.0

    @property
    def total(self) -> float:
        return self.promised[-1] if self.promised else 0.0

    @property
    def plan(self) -> Gain:
        return self.real[-1] if self.real else NOTHING

    def step(self, number: int) -> Gain:
        """What move ``number`` (from 1) added to the ones before it."""
        before = self.real[number - 2] if number > 1 else NOTHING
        after = self.real[number - 1]
        return after[0] - before[0], after[1] - before[1]

    def promised_step(self, number: int) -> float:
        return self.promised[number - 1] - (self.promised[number - 2] if number > 1 else 0.0)


def replay_plans(season: int, matchup: int) -> list[PlanTrial]:
    return [try_plan(now) for now in situations(season, matchup)]


def try_plan(now: Situation) -> PlanTrial:
    roster, stay = now.roster, now.result(now.roster)

    def gained(players: Sequence) -> Gain:
        wins, categories = now.result(players)
        return wins - stay[0], categories - stay[1]

    before = now.week.odds(roster).win_share
    ranked = rank_pickups(roster, now.candidates, now.week, len(roster))
    moves = plan_moves(roster, ranked, now.week, len(roster), (), MAX_PLANNED_ADDS)
    real, after = [], tuple(roster)
    for move in moves:
        after = swap_in(after, move)
        real.append(gained(after))
    weakest = {p.player_id for p in sorted(roster, key=lambda p: p.value)[: len(moves)]}
    hot = [*(p for p in roster if p.player_id not in weakest), *now.hottest[: len(moves)]]
    return PlanTrial(
        now.key, now.when, now.season, before,
        [m.after.win_share - before for m in moves], real, gained(hot) if moves else NOTHING,
    )  # fmt: skip


def planned_by_the_app(trial: PlanTrial) -> bool:
    """The app makes no plan for a week that is nearly won, and has other rules for a long shot."""
    return bool(trial.moves) and classify(trial.win_chance) not in ("safe_win", "long_shot")


def show(name: str, trials: Sequence[PlanTrial], value: Callable[[PlanTrial], Gain]) -> None:
    if not trials:
        print(f"  {name:44} none")
        return
    wins, cats = (margin_of_error([(t.key, value(t)[i]) for t in trials]) for i in (0, 1))
    print(
        f"  {name:44}{len(trials):6}   wins {wins[0]:+.1%} ±{wins[1]:.1%}   categories {cats[0]:+.2f} ±{cats[1]:.2f}"
    )


def kept(trials: Sequence[PlanTrial]) -> str:
    """Share of the simulated gain that was real, for the first move and for the whole plan."""
    promised = [(t.key, t.first, t.total) for t in trials]
    if not sum(total for *_, total in promised):
        return "n/a"
    first = sum(t.real[0][0] for t in trials) / sum(p for _, p, _ in promised)
    plan = sum(t.plan[0] for t in trials) / sum(p for *_, p in promised)
    return f"first move {first:.2f}, whole plan {plan:.2f}"


def report(trials: Sequence[PlanTrial]) -> None:
    bar = WORTHWHILE_PICKUP_GAIN
    close = [t for t in trials if planned_by_the_app(t)]
    print(f"{len(close)} close weeks with a plan, of {len(trials)}. ± is the 95% margin.")
    for when in dict.fromkeys(t.when for t in close):
        group = [t for t in close if t.when == when]
        several = [t for t in group if t.moves > 1]
        print(f"\n{when}")
        show("whole plan", group, lambda t: t.plan)
        show("as many adds on the hottest players", group, lambda t: t.hottest)
        show("first move only", group, lambda t: t.real[0])
        show("plan minus first move (2+ moves)", several, lambda t: _minus(t.plan, t.real[0]))
        for number in range(1, MAX_PLANNED_ADDS + 1):
            show(
                f"  move {number} on its own",
                [t for t in group if t.moves >= number],
                lambda t, n=number: t.step(n),
            )
    print(
        f"\nWhole plans by simulated gain. The bar is {bar:.0%}, or {bar * PICKUP_GAIN_KEPT:.1%} as shown to users."
    )
    show("one move clears the bar", [t for t in close if t.first >= bar], lambda t: t.plan)
    small = [t for t in close if t.first < bar <= t.total]
    show("THE QUESTION: only the total clears it", small, lambda t: t.plan)
    for when in dict.fromkeys(t.when for t in close):
        show(f"  {when}", [t for t in small if t.when == when], lambda t: t.plan)
    for name, wanted in (("settings measured here", True), ("other seasons", False)):
        show(f"  {name}", [t for t in small if (t.season in MEASURED_ON) == wanted], lambda t: t.plan)
    show("  the same weeks, first move only", small, lambda t: t.real[0])
    show("not even the total clears it", [t for t in close if t.total < bar], lambda t: t.plan)
    print(f"\nShare of the simulated win gain that was real (the app assumes {PICKUP_GAIN_KEPT:.2f})")
    for name, group in (
        ("all", close),
        ("settings measured here", [t for t in close if t.season in MEASURED_ON]),
        ("other seasons", [t for t in close if t.season not in MEASURED_ON]),
        ("only the total clears the bar", small),
    ):
        print(f"  {name:32} {kept(group)}")


def _minus(a: Gain, b: Gain) -> Gain:
    return a[0] - b[0], a[1] - b[1]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--save", metavar="NAME", help="Keep the results to report again later.")
    parser.add_argument("--load", metavar="NAME", help="Report saved results instead of replaying.")
    seasons_option(parser)
    args = parser.parse_args()
    if args.load:
        saved = DATA / f"{args.load}.json"
        if not saved.exists():
            raise SystemExit(f"No saved results named {args.load!r}.")
        report([PlanTrial(**row) for row in json.loads(saved.read_text(encoding="utf-8"))])
        return
    jobs = [
        (s, mp)
        for s in chosen_seasons("league", args.seasons)
        for mp in league(s).matchup_days
        if mp >= FIRST_MATCHUP
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        trials = list(itertools.chain.from_iterable(pool.map(replay_plans, *zip(*jobs, strict=True))))
    if args.save:
        (DATA / f"{args.save}.json").write_text(json.dumps([asdict(t) for t in trials]), encoding="utf-8")
    report(trials)


if __name__ == "__main__":
    main()
