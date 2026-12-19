"""Is the trade math right, and do the suggested deals work out? Tries deals that were never made.

    uv run python backtest/trades.py

Estimates each deal with the app's quick search at three points in every season, then scores it with
what the players really did. Rosters are frozen after the deal. Takes about two minutes.
"""

import itertools
import random
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from statistics import fmean

from fantasy_basketball_mcp.projection import PlayerOutlook
from fantasy_basketball_mcp.season import DAYS_PER_WEEK
from fantasy_basketball_mcp.trade import TimeFrame
from fantasy_basketball_mcp.trade_search import Candidate, search, typical_week
from fantasy_basketball_mcp.trade_tools import FINALISTS_PER_PARTNER, MIN_SHARED_GAIN, pick_finalists
from history import STAT_IDS, Box, add_up, league, players, seasons_from_command_line
from replay import WORKERS, league_baseline, margin_of_error, outcome, outlooks

SNAPSHOTS = (6, 10, 14)  # matchups at which deals are tried
SUGGESTED = 4  # deals per team, as the tool shows by default
RANDOM_DEALS = 60  # per team
BANDS = ((0.0, 0.03), (0.03, 0.06), (0.06, 1.0))


@dataclass(frozen=True)
class Outcome:
    team: str
    suggested: bool
    predicted: tuple[float, float]  # proposer, partner
    real: tuple[float, float]


def produced(season: int, roster: Sequence[PlayerOutlook], weeks: Sequence[list[int]]) -> list[Box]:
    """Each week's totals if everyone who played had started."""
    logs = players(season)
    nothing = dict.fromkeys(STAT_IDS, 0.0)
    return [
        add_up([nothing, *(logs[p.player_id].games[d] for p in roster for d in days if d in p.game_periods)])
        for days in weeks
    ]


def try_deals(season: int, snapshot: int, team: int) -> list[Outcome]:
    past = league(season)
    weeks = [days for mp, days in past.matchup_days.items() if mp >= snapshot]
    days = [d for week in weeks for d in week]
    baseline = league_baseline(season, days[0])
    rosters = {tid: outlooks(season, tid, days, baseline) for tid in past.lineups[days[0]]}
    frame = TimeFrame("rest of season", tuple(days), DAYS_PER_WEEK)
    typical = {p.player_id: typical_week(p, frame) for roster in rosters.values() for p in roster}
    deals = list(search(team, rosters, typical, past.categories))
    real_weeks = {tid: produced(season, roster, weeks) for tid, roster in rosters.items()}

    def win_rate(totals: list[Box], outside: tuple[int, int]) -> float:
        return fmean(
            outcome(mine, theirs, past.categories)
            for tid, rival in real_weeks.items()
            if tid not in outside
            for mine, theirs in zip(totals, rival, strict=True)
        )

    def score(deal: Candidate, suggested: bool) -> Outcome:
        pair = (team, deal.partner_id)
        real = []
        for tid, out, back in ((team, deal.give, deal.receive), (deal.partner_id, deal.receive, deal.give)):
            gone = {p.player_id for p in out}
            after = [*(p for p in rosters[tid] if p.player_id not in gone), *back]
            real.append(win_rate(produced(season, after, weeks), pair) - win_rate(real_weeks[tid], pair))
        return Outcome(f"{season}-{team}", suggested, (deal.my_gain, deal.partner_gain), (real[0], real[1]))

    best = [d for d in pick_finalists(deals, FINALISTS_PER_PARTNER) if d.shared_gain >= MIN_SHARED_GAIN]
    rng = random.Random(f"{season}-{snapshot}-{team}")  # noqa: S311 - sampling, not cryptography
    return [score(d, True) for d in best[:SUGGESTED]] + [
        score(d, False) for d in rng.sample(deals, RANDOM_DEALS)
    ]


def show(name: str, values: list[tuple[str, float]]) -> None:
    average, margin = margin_of_error(values)
    print(f"  {name:22} {100 * average:+.1f} points ±{100 * margin:.1f}")


def main() -> None:
    jobs = [
        (s, snap, team)
        for s in seasons_from_command_line("league", __doc__)
        for snap in SNAPSHOTS
        if snap in league(s).matchup_days  # 2020-21 was shorter
        for team in league(s).lineups[league(s).matchup_days[snap][0]]
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        results = list(itertools.chain.from_iterable(pool.map(try_deals, *zip(*jobs, strict=True))))
    suggested = [r for r in results if r.suggested]
    print(
        f"{len(suggested)} suggested deals. Change in the chance to win a typical matchup; ± is the 95% margin."
    )
    for side, name in enumerate(("proposer", "partner")):
        show(f"{name}, predicted", [(r.team, r.predicted[side]) for r in suggested])
        show(f"{name}, real", [(r.team, r.real[side]) for r in suggested])
    both = fmean(r.real[0] > 0 and r.real[1] > 0 for r in suggested)
    print(f"  Both teams really gained in {both:.0%} of them.")

    print("\nRandom deals: how often was the predicted direction right?")
    sides = [(p, r) for o in results if not o.suggested for p, r in zip(o.predicted, o.real, strict=True)]
    for low, high in BANDS:
        band = [(p > 0) == (r > 0) for p, r in sides if low <= abs(p) < high]
        label = f"{low:.0%} to {high:.0%}" if high < 1 else f"{low:.0%} or more"
        print(f"  predicted change of {label:12} {fmean(band):.0%} of {len(band):,}")


if __name__ == "__main__":
    main()
