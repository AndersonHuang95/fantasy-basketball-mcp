"""A quick estimate of many trades, to find the few worth simulating.

Adding up each player's typical matchup is far cheaper than setting a lineup for
every day, and close enough to rank trades: it ignores crowded lineups and the
small links between categories. ``trade.SeasonModel`` has the final say.
"""

import itertools
import math
from bisect import bisect_right
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass

from .constants import COMPONENTS, LOWER_IS_BETTER
from .projection import Covariance, PlayerOutlook, project_team
from .simulation import category_totals
from .trade import TimeFrame

ONE_FOR_ONE_POOL = 11  # best players per team considered
TWO_FOR_TWO_POOL = 9
CURVE_POINTS = 61

# Each player's average and spread over a typical matchup, with every game counted.
PlayerWeeks = Mapping[int, "Week"]


@dataclass(frozen=True)
class Week:
    mean: tuple[float, ...]  # in the order of COMPONENTS
    covariance: Covariance


@dataclass(frozen=True, eq=False)  # compared by identity, so deals can be dictionary keys
class Candidate:
    partner_id: int
    give: tuple[PlayerOutlook, ...]
    receive: tuple[PlayerOutlook, ...]
    my_gain: float  # estimated change in the chance to win a matchup
    partner_gain: float

    @property
    def shared_gain(self) -> float:
        """The smaller gain: a deal is only as good as it is for the side that likes it less."""
        return min(self.my_gain, self.partner_gain)


def typical_week(player: PlayerOutlook, frame: TimeFrame) -> Week:
    always_starts = project_team(
        [player], dict.fromkeys(player.slots, 1), frame.periods, separate_weeks=True
    ).scaled(frame.matchup_days / len(frame.periods))
    return Week(
        tuple(always_starts.mean[c] for c in COMPONENTS),
        {a: {b: always_starts.covariance(a, b) for b in COMPONENTS} for a in COMPONENTS},
    )


class QuickOdds:
    """One team's chance against the average rival, as a function of its box-score totals."""

    def __init__(
        self,
        team_id: int,
        rosters: Mapping[int, Sequence[PlayerOutlook]],
        weeks: PlayerWeeks,
        categories: Sequence[str],
        punted: Collection[str] = (),
    ) -> None:
        self._categories = [c for c in categories if c not in punted]
        self._needed = len(categories) / 2
        self.mean = _add(weeks[p.player_id].mean for p in rosters[team_id])
        mine = _category_spread(rosters[team_id], weeks, categories)
        rivals = [_category_spread(r, weeks, categories) for tid, r in rosters.items() if tid != team_id]
        self._curves = {c: _curve(mine[c][1], [r[c] for r in rivals], c) for c in self._categories}
        self.now = self.chance(self.mean)

    def chance(self, mean: Sequence[float]) -> float:
        """Chance of winning more than half the categories, with ties as half a win."""
        totals = category_totals(dict(zip(COMPONENTS, mean, strict=True)))
        wins = [1.0]  # wins[k] = chance of having won exactly k categories so far
        for category in self._categories:
            p = _read(self._curves[category], totals[category])
            wins = [
                (wins[k] * (1 - p) if k < len(wins) else 0.0) + (wins[k - 1] * p if k else 0.0)
                for k in range(len(wins) + 1)
            ]
        return sum(
            w * (1.0 if k > self._needed else 0.5 if k == self._needed else 0.0) for k, w in enumerate(wins)
        )


def search(
    my_id: int,
    rosters: Mapping[int, Sequence[PlayerOutlook]],
    weeks: PlayerWeeks,
    categories: Sequence[str],
    punted: Collection[str] = (),
    partners: Collection[int] | None = None,
    untouchable: Collection[int] = (),
) -> Iterator[Candidate]:
    """Every 1-for-1 and 2-for-2 deal with ``partners``, best players only. ``punted`` is mine."""
    mine = QuickOdds(my_id, rosters, weeks, categories, punted)
    my_players = _tradeable(rosters[my_id], untouchable)
    for partner_id, roster in rosters.items():
        if partner_id == my_id or (partners is not None and partner_id not in partners):
            continue
        theirs = QuickOdds(partner_id, rosters, weeks, categories)
        for give, receive in _packages(my_players, _tradeable(roster, untouchable)):
            out, back = (_add(weeks[p.player_id].mean for p in side) for side in (give, receive))
            change = [b - o for b, o in zip(back, out, strict=True)]
            yield Candidate(
                partner_id,
                give,
                receive,
                mine.chance([m + c for m, c in zip(mine.mean, change, strict=True)]) - mine.now,
                theirs.chance([m - c for m, c in zip(theirs.mean, change, strict=True)]) - theirs.now,
            )


def _tradeable(roster: Sequence[PlayerOutlook], untouchable: Collection[int]) -> list[PlayerOutlook]:
    """Healthy players, best first. Injured ones are hard to price and to sell."""
    healthy = (p for p in roster if not (p.on_ir or p.missed_games or p.player_id in untouchable))
    return sorted((p for p in healthy if any(p.components.values())), key=lambda p: p.value, reverse=True)


def _packages(
    mine: Sequence[PlayerOutlook], theirs: Sequence[PlayerOutlook]
) -> Iterator[tuple[tuple[PlayerOutlook, ...], tuple[PlayerOutlook, ...]]]:
    for size, pool in ((1, ONE_FOR_ONE_POOL), (2, TWO_FOR_TWO_POOL)):
        yield from itertools.product(
            itertools.combinations(mine[:pool], size), itertools.combinations(theirs[:pool], size)
        )


def _add(rows: Iterator[tuple[float, ...]]) -> list[float]:
    return [sum(column) for column in zip(*rows, strict=True)] or [0.0] * len(COMPONENTS)


def _category_spread(
    roster: Sequence[PlayerOutlook], weeks: PlayerWeeks, categories: Sequence[str]
) -> dict[str, tuple[float, float]]:
    """Average and variance of each category for a whole roster."""
    mean = dict(zip(COMPONENTS, _add(weeks[p.player_id].mean for p in roster), strict=True))
    totals = category_totals(mean)
    covariance = {
        a: {b: sum(weeks[p.player_id].covariance[a][b] for p in roster) for b in COMPONENTS}
        for a in COMPONENTS
    }
    result = {}
    for category in categories:
        slope = _slope(category, mean, totals)
        variance = sum(slope[a] * slope[b] * covariance[a][b] for a in slope for b in slope)
        result[category] = (totals[category], variance)
    return result


def _slope(category: str, mean: Mapping[str, float], totals: Mapping[str, float]) -> dict[str, float]:
    """How much a category moves per extra unit of each component."""
    if category == "PTS":
        return {"2PM": 2.0, "3PM": 3.0, "FTM": 1.0}
    if category in ("FG%", "FT%"):
        makes, misses = (("2PM", "3PM"), "FGMISS") if category == "FG%" else (("FTM",), "FTMISS")
        attempts = sum(mean[c] for c in makes) + mean[misses] or 1.0
        pct = totals[category]
        return {**dict.fromkeys(makes, (1 - pct) / attempts), misses: -pct / attempts}
    return {category: 1.0}


Curve = tuple[list[float], list[float]]


def _curve(variance: float, rivals: Sequence[tuple[float, float]], category: str) -> Curve:
    """Chance of winning a category at evenly spaced totals. Reading it beats recomputing it."""
    spreads = [math.sqrt(variance + v) or 1e-9 for _, v in rivals]
    low = min(m - 3 * s for (m, _), s in zip(rivals, spreads, strict=True))
    high = max(m + 3 * s for (m, _), s in zip(rivals, spreads, strict=True))
    xs = [low + (high - low) * i / (CURVE_POINTS - 1) for i in range(CURVE_POINTS)]
    above = [
        sum(
            0.5 * (1 + math.erf((x - m) / (s * math.sqrt(2))))
            for (m, _), s in zip(rivals, spreads, strict=True)
        )
        / len(rivals)
        for x in xs
    ]
    return xs, [1 - p for p in above] if category in LOWER_IS_BETTER else above


def _read(curve: Curve, x: float) -> float:
    xs, ys = curve
    i = min(max(bisect_right(xs, x), 1), len(xs) - 1)
    share = min(max((x - xs[i - 1]) / (xs[i] - xs[i - 1]), 0.0), 1.0)
    return ys[i - 1] + share * (ys[i] - ys[i - 1])
