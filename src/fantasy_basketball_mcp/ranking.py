"""Ranks add/drops by how much they help win one matchup. Knows nothing about ESPN, so the backtest uses it too."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from .constants import PICKUP_GAIN_KEPT, PICKUP_SIMULATIONS, WORTHWHILE_PICKUP_GAIN
from .projection import PlayerOutlook, project_team
from .season import ScoringPeriod
from .simulation import MatchupOdds, Totals, matchup_odds, sample_weeks

SHORTLIST_BY_RATING = 7
SHORTLIST_BY_GAMES = 8
DROP_CANDIDATES = 3
PLAN_CANDIDATES = 6  # players considered for the second and later moves of a plan
SMALLEST_PLAN_STEP = 0.01  # simulated; a move adding less than this is not worth making even in a set


@dataclass(frozen=True)
class Week:
    """The matchup a pickup has to help win."""

    opponent: Sequence[Totals]  # simulated
    banked: Mapping[str, float]  # what my team has already scored
    periods: Sequence[ScoringPeriod]
    slot_counts: Mapping[str, int]
    categories: Sequence[str]
    seed: str
    simulations: int = PICKUP_SIMULATIONS

    def odds(self, roster: Sequence[PlayerOutlook]) -> MatchupOdds:
        projection = project_team(roster, self.slot_counts, self.periods).with_pickups(len(self.periods))
        # The same seed for every version of the roster, so differences are not luck.
        mine = sample_weeks(projection, self.seed, self.banked, self.simulations)
        return matchup_odds(mine, self.opponent, self.categories)


@dataclass(frozen=True)
class Pickup:
    add: PlayerOutlook
    drop: PlayerOutlook | None  # None if there is an open spot
    before: MatchupOdds
    after: MatchupOdds

    @property
    def simulated_gain(self) -> float:
        return self.after.win_share - self.before.win_share

    @property
    def realistic_gain(self) -> float:
        """Picking the best of many options also picks the luckiest, so most of the gain is not real."""
        return self.simulated_gain * PICKUP_GAIN_KEPT

    @property
    def worth_a_move(self) -> bool:
        return self.simulated_gain >= WORTHWHILE_PICKUP_GAIN


def shortlist(
    available: Sequence[PlayerOutlook], periods: Sequence[ScoringPeriod], worthless: float
) -> tuple[PlayerOutlook, ...]:
    """The best players per game, and those whose games left add up to the most.

    ``worthless`` is the rating of a player who produces nothing.
    """
    games = {p.player_id: sum(p.can_play(d) for d in periods) for p in available}
    useful = [p for p in available if games[p.player_id]]
    by_rating = sorted(useful, key=lambda p: p.value, reverse=True)[:SHORTLIST_BY_RATING]
    by_games = sorted(useful, key=lambda p: (p.value - worthless) * games[p.player_id], reverse=True)
    chosen = {p.player_id: p for p in (*by_rating, *by_games[:SHORTLIST_BY_GAMES])}
    return tuple(chosen.values())


def rank_pickups(
    roster: Sequence[PlayerOutlook],
    candidates: Sequence[PlayerOutlook],
    week: Week,
    active_spots: int,
    keep: Collection[int] = (),
) -> tuple[Pickup, ...]:
    """The best drop for each candidate, biggest gain first. Moves that do not help are left out.

    ``roster`` excludes injured reserve.
    """
    before = week.odds(roster)
    droppable = sorted((p for p in roster if p.player_id not in keep), key=lambda p: p.value)
    drops: Sequence[PlayerOutlook | None] = droppable[:DROP_CANDIDATES]
    if len(roster) < active_spots:
        drops = [None]
    best = []
    for add in candidates:
        options = [
            Pickup(add, drop, before, week.odds([*(p for p in roster if p is not drop), add]))
            for drop in drops
        ]
        if options:
            best.append(max(options, key=lambda o: o.simulated_gain))
    return tuple(
        sorted((p for p in best if p.simulated_gain > 0), key=lambda p: p.simulated_gain, reverse=True)
    )


def swap_in(roster: Sequence[PlayerOutlook], pickup: Pickup) -> tuple[PlayerOutlook, ...]:
    """The roster after a pickup."""
    return (*(p for p in roster if p is not pickup.drop), pickup.add)


def plan_moves(
    roster: Sequence[PlayerOutlook],
    ranked: Sequence[Pickup],
    week: Week,
    active_spots: int,
    keep: Collection[int],
    adds: int,
) -> tuple[Pickup, ...]:
    """Up to ``adds`` moves that work together, each chosen with the earlier ones already made.

    ``ranked`` is the result of ``rank_pickups`` for the same roster. Moves chosen one at a time would
    overstate their total, because two pickups often help the same category or need the same drop.
    """
    plan: tuple[Pickup, ...] = ()
    candidates = [p.add for p in ranked[:PLAN_CANDIDATES]]
    while ranked and len(plan) < adds and ranked[0].simulated_gain >= SMALLEST_PLAN_STEP:
        plan = (*plan, ranked[0])
        if len(plan) == adds:
            break
        roster = swap_in(roster, ranked[0])
        added = {p.add.player_id for p in plan}
        rest = [c for c in candidates if c.player_id not in added]
        ranked = rank_pickups(roster, rest, week, active_spots, {*keep, *added})
    return plan
