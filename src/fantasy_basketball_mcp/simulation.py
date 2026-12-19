"""Monte Carlo win probabilities for category matchups."""

import math
import random
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from operator import mul

from .constants import (
    COMPONENTS,
    LOWER_IS_BETTER,
    RANGE_SCENARIOS,
    RANGE_SIMULATIONS,
    RATIO_CATS,
    SIMULATIONS,
)
from .projection import Covariance, TeamProjection

# Category totals for one simulated (or expected) week.
Totals = dict[str, float]

NOTHING_BANKED: Mapping[str, float] = {}


def category_totals(components: Mapping[str, float], banked: Mapping[str, float] = NOTHING_BANKED) -> Totals:
    """Combine future components with stats already scored this week."""
    fgm = components["2PM"] + components["3PM"] + banked.get("FGM", 0.0)
    fga = components["2PM"] + components["3PM"] + components["FGMISS"] + banked.get("FGA", 0.0)
    ftm = components["FTM"] + banked.get("FTM", 0.0)
    fta = components["FTM"] + components["FTMISS"] + banked.get("FTA", 0.0)
    points = 2 * components["2PM"] + 3 * components["3PM"] + components["FTM"]
    return {
        "PTS": points + banked.get("PTS", 0.0),
        "FG%": fgm / fga if fga else 0.0,
        "FT%": ftm / fta if fta else 0.0,
        **{c: components[c] + banked.get(c, 0.0) for c in ("REB", "AST", "STL", "BLK", "3PM", "TO")},
    }


def sample_weeks(
    projection: TeamProjection,
    seed: str,
    banked: Mapping[str, float] = NOTHING_BANKED,
    simulations: int = SIMULATIONS,
) -> list[Totals]:
    """Simulate a team's totals.

    Reusing a seed for the same team before and after a roster move gives both
    versions the same luck, so their difference reflects the move, not noise.
    """
    rng = random.Random(seed)  # noqa: S311 - simulation, not cryptography
    means = [projection.mean[c] for c in COMPONENTS]
    rows = _cholesky([[projection.covariance(a, b) for b in COMPONENTS] for a in COMPONENTS])
    totals = []
    for _ in range(simulations):
        draws = [rng.gauss(0.0, 1.0) for _ in COMPONENTS]
        week = [max(0, round(m + sum(map(mul, row, draws)))) for m, row in zip(means, rows, strict=True)]
        totals.append(category_totals(dict(zip(COMPONENTS, week, strict=True)), banked))
    return totals


def _cholesky(matrix: Sequence[Sequence[float]]) -> list[list[float]]:
    """Lower-triangular rows that turn independent draws into correlated ones.

    Component i of the result is ``sum(row[i][k] * draw[k])``. A component that
    cannot vary (nobody produces it) gets a row of zeros.
    """
    rows: list[list[float]] = []
    for i, target in enumerate(matrix):
        row: list[float] = []
        for j, other in enumerate(rows):
            rest = target[j] - sum(map(mul, row, other))
            row.append(rest / other[j] if other[j] > 0 else 0.0)
        row.append(math.sqrt(max(target[i] - sum(x * x for x in row), 0.0)))
        rows.append(row)
    return rows


@dataclass(frozen=True)
class MatchupOdds:
    """Outcome probabilities from the first team's point of view."""

    win: float
    tie: float
    expected_categories: float  # ties count half
    category_win: Mapping[str, float]
    category_tie: Mapping[str, float]

    @property
    def win_share(self) -> float:
        """Win probability with ties counted as half a win."""
        return self.win + self.tie / 2


def matchup_odds(
    mine: Sequence[Totals],
    theirs: Sequence[Totals],
    categories: Sequence[str],
    punted: Collection[str] = (),
) -> MatchupOdds:
    """Compare paired simulations; the matchup goes to whoever wins more categories.

    Categories ``punted`` by the first team count as lost, so the matchup has to
    be won with the others. Their own category odds are still reported.
    """
    if len(mine) != len(theirs) or not mine:
        raise ValueError("Both teams need the same non-zero number of simulations.")
    wins = dict.fromkeys(categories, 0)
    ties = dict.fromkeys(categories, 0)
    matchup_wins = matchup_ties = 0
    for a, b in zip(mine, theirs, strict=True):
        margin = 0
        for cat in categories:
            x, y = a[cat], b[cat]
            won = x != y and (x > y) != (cat in LOWER_IS_BETTER)
            wins[cat] += won
            ties[cat] += x == y
            if cat in punted:
                margin -= 1
            elif x != y:
                margin += 1 if won else -1
        matchup_wins += margin > 0
        matchup_ties += margin == 0
    n = len(mine)
    return MatchupOdds(
        win=matchup_wins / n,
        tie=matchup_ties / n,
        expected_categories=sum(wins[c] + ties[c] / 2 for c in categories) / n,
        category_win={c: wins[c] / n for c in categories},
        category_tie={c: ties[c] / n for c in categories},
    )


def win_probability_range(
    mine: TeamProjection,
    theirs: TeamProjection,
    banked_mine: Mapping[str, float],
    banked_theirs: Mapping[str, float],
    categories: Sequence[str],
    seed: str,
) -> tuple[float, float]:
    """Where the win probability would land if we knew how good the players really are.

    Each scenario shifts both teams' averages by a typical error, then replays
    the matchup with only luck left. The middle 80% of those answers is the range.
    """
    rng = random.Random(seed)  # noqa: S311 - simulation, not cryptography
    spreads = [_spread(team.misjudged) for team in (mine, theirs)]
    wins = []
    for scenario in range(RANGE_SCENARIOS):
        # Fresh luck each time. Sharing it would push the whole range off-center.
        samples = [
            sample_weeks(_shifted(team, spread, rng), f"{seed}-{scenario}-{side}", banked, RANGE_SIMULATIONS)
            for side, (team, spread, banked) in enumerate(
                zip((mine, theirs), spreads, (banked_mine, banked_theirs), strict=True)
            )
        ]
        wins.append(matchup_odds(samples[0], samples[1], categories).win)
    wins.sort()
    tail = RANGE_SCENARIOS // 10
    return wins[tail], wins[-1 - tail]


def _spread(covariance: Covariance) -> list[list[float]]:
    return _cholesky([[covariance[a][b] for b in COMPONENTS] for a in COMPONENTS])


def _shifted(team: TeamProjection, spread: Sequence[Sequence[float]], rng: random.Random) -> TeamProjection:
    """One version of how good the players really are, with no doubt left about it."""
    draws = [rng.gauss(0.0, 1.0) for _ in COMPONENTS]
    return replace(
        team,
        mean={
            c: max(0.0, team.mean[c] + sum(map(mul, row, draws)))
            for c, row in zip(COMPONENTS, spread, strict=True)
        },
        misjudged={a: dict.fromkeys(COMPONENTS, 0.0) for a in COMPONENTS},
    )


def average_odds(odds: Sequence[MatchupOdds]) -> MatchupOdds:
    """Average several matchups, e.g. one team against every rival."""
    if not odds:
        raise ValueError("At least one opponent is required.")
    n = len(odds)
    categories = odds[0].category_win
    return MatchupOdds(
        win=sum(o.win for o in odds) / n,
        tie=sum(o.tie for o in odds) / n,
        expected_categories=sum(o.expected_categories for o in odds) / n,
        category_win={c: sum(o.category_win[c] for o in odds) / n for c in categories},
        category_tie={c: sum(o.category_tie[c] for o in odds) / n for c in categories},
    )


def with_shot_volume(
    banked: Mapping[str, float], team_rates: Mapping[str, float]
) -> tuple[Mapping[str, float], bool]:
    """Fill in makes and attempts if a live score only has percentages.

    Attempts are estimated from points scored, using the roster's usual shots
    per point. Returns ``(banked, was_estimated)``.
    """
    points_rate = team_rates["PTS"]
    estimated: dict[str, float] = {}
    for cat, (made, attempted) in RATIO_CATS.items():
        if not banked.get(cat) or banked.get(attempted) or not points_rate:
            continue
        attempts = banked.get("PTS", 0.0) * team_rates[attempted] / points_rate
        estimated |= {attempted: attempts, made: attempts * banked[cat]}
    return {**banked, **estimated}, bool(estimated)
