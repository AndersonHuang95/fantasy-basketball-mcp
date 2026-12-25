"""Spreads pickups over a matchup: who to add on which day, and who makes room.

Knows nothing about ESPN, so the backtest uses it too (backtest/streaming.py).
"""

import itertools
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from .projection import PlayerOutlook
from .ranking import DROP_CANDIDATES, SMALLEST_PLAN_STEP, Week
from .season import ScoringPeriod
from .simulation import MatchupOdds

SCREENING_SIMULATIONS = 400  # enough to find the promising moves
FINALISTS = 8  # moves compared again with every simulation

Way = Literal["day_one", "one_spot", "any_day"]


@dataclass(frozen=True)
class Stint:
    """A player holding a roster spot from ``first`` until the next stint in that spot begins."""

    player: PlayerOutlook | None  # None for a spot that starts empty
    first: ScoringPeriod


Spot = tuple[Stint, ...]  # whoever has the spot today comes first
Schedule = tuple[Spot, ...]


@dataclass(frozen=True)
class Move:
    """One add, with the days it covers."""

    add: PlayerOutlook
    drop: PlayerOutlook | None
    day: ScoringPeriod  # the first day the new player has a game
    until: ScoringPeriod  # the day after the last one
    free_from: (
        ScoringPeriod  # the player dropped has no game from here to ``day``, so the move can be made early
    )


def start_schedule(
    roster: Sequence[PlayerOutlook], first_day: ScoringPeriod, active_spots: int | None = None
) -> Schedule:
    empty = max(0, (active_spots or 0) - len(roster))
    return tuple((Stint(p, first_day),) for p in (*roster, *[None] * empty))


def windows(spot: Spot, end: ScoringPeriod) -> Iterator[tuple[Stint, ScoringPeriod]]:
    """Each stint with the day after it ends."""
    for stint, following in itertools.zip_longest(spot, spot[1:]):
        yield stint, following.first if following else end


def roster_of(schedule: Schedule, end: ScoringPeriod) -> list[PlayerOutlook]:
    """Everyone in the schedule, each with only the games played while on the team."""
    return [
        replace(s.player, game_periods=frozenset(d for d in s.player.game_periods if s.first <= d < until))
        if len(spot) > 1
        else s.player
        for spot in schedule
        for s, until in windows(spot, end)
        if s.player and until > s.first
    ]


def added(schedule: Schedule) -> list[tuple[PlayerOutlook, ScoringPeriod]]:
    """Every pickup and the day it starts."""
    return [(stint.player, stint.first) for spot in schedule for stint in spot[1:] if stint.player]


def only(schedule: Schedule, wanted: Callable[[PlayerOutlook, ScoringPeriod], bool]) -> Schedule:
    """The schedule with some pickups left out. The player before each one stays longer."""
    return tuple(
        (spot[0], *(s for s in spot[1:] if s.player and wanted(s.player, s.first))) for spot in schedule
    )


def moves_of(schedule: Schedule, end: ScoringPeriod, first_day: ScoringPeriod) -> list[Move]:
    """The adds in the order they are made."""
    moves = []
    for spot in schedule:
        for (before, _), (stint, until) in itertools.pairwise(windows(spot, end)):
            if stint.player is None:
                continue
            played = [d for d in spot_games(before) if before.first <= d < stint.first]
            free_from = max([first_day, before.first, *(d + 1 for d in played)])
            moves.append(
                Move(
                    stint.player,
                    before.player,
                    stint.first,
                    until,
                    ScoringPeriod(min(free_from, stint.first)),
                )
            )
    return sorted(moves, key=lambda m: (m.day, m.free_from))


def spot_games(stint: Stint) -> list[ScoringPeriod]:
    return sorted(d for d in stint.player.game_periods if stint.player.can_play(d)) if stint.player else []


def next_moves(
    schedule: Schedule,
    candidates: Sequence[PlayerOutlook],
    days: Sequence[ScoringPeriod],
    way: Way,
    keep: Collection[int] = (),
) -> Iterator[Schedule]:
    """Every schedule with one more pickup.

    A pickup starts on a day with a game, since starting sooner only gives up the other player's games.
    """
    if not days:
        return
    end = ScoringPeriod(days[-1] + 1)
    spots = _spots_to_use(schedule, way, keep)
    used = {player.player_id for player, _ in added(schedule)}
    for add in (c for c in candidates if c.player_id not in used):
        starts = [days[0]] if way == "day_one" else [d for d in days if add.can_play(d)]
        for i, day in itertools.product(spots, starts):
            for place, (stint, until) in enumerate(windows(schedule[i], end)):
                # A pickup must stay at least a day. Whoever has the spot today can go at once.
                if stint.first + (place > 0) <= day < until:
                    spot = (*schedule[i][: place + 1], Stint(add, day), *schedule[i][place + 1 :])
                    yield (*schedule[:i], spot, *schedule[i + 1 :])


def _spots_to_use(schedule: Schedule, way: Way, keep: Collection[int]) -> list[int]:
    """An empty spot if there is one, otherwise those of the weakest players, plus spots already in use."""
    reused = [i for i, spot in enumerate(schedule) if len(spot) > 1]
    if way == "one_spot" and reused:
        return reused
    untouched = [(i, spot[0].player) for i, spot in enumerate(schedule) if len(spot) == 1]
    empty = [i for i, player in untouched if player is None]
    held = [(i, player) for i, player in untouched if player and player.player_id not in keep]
    weakest = [i for i, _ in sorted(held, key=lambda pair: pair[1].value)[:DROP_CANDIDATES]]
    fresh = empty[:1] or weakest
    return fresh if way == "day_one" else [*fresh, *reused]


class Forecast:
    """Win chances of schedules. Remembers them, because the ways to plan share many schedules."""

    def __init__(self, week: Week) -> None:
        self.week = week
        self.end = ScoringPeriod(week.periods[-1] + 1)
        self._quick = replace(
            week, simulations=SCREENING_SIMULATIONS, opponent=week.opponent[:SCREENING_SIMULATIONS]
        )
        self._known: dict[tuple[bool, frozenset[tuple[int, frozenset[ScoringPeriod]]]], float] = {}

    def odds(self, schedule: Schedule) -> MatchupOdds:
        return self.week.odds(roster_of(schedule, self.end))

    def chance(self, schedule: Schedule, quick: bool = False) -> float:
        players = roster_of(schedule, self.end)
        key = quick, frozenset((p.player_id, p.game_periods) for p in players)
        if key not in self._known:
            self._known[key] = (self._quick if quick else self.week).odds(players).win_share
        return self._known[key]

    def best(self, options: Sequence[Schedule]) -> tuple[float, Schedule] | None:
        """The likeliest to win: all of them compared quickly, then the leaders with every simulation."""
        leaders = sorted(options, key=lambda s: self.chance(s, quick=True), reverse=True)[:FINALISTS]
        return max(((self.chance(s), s) for s in leaders), key=lambda pair: pair[0], default=None)


def add_moves(
    schedule: Schedule,
    candidates: Sequence[PlayerOutlook],
    forecast: Forecast,
    way: Way,
    first_day: ScoringPeriod,
    adds: int,
    keep: Collection[int] = (),
) -> tuple[Schedule, float]:
    """The best move, then the best one given that, until ``adds`` are planned. Returns the simulated gain too."""
    days = [d for d in forecast.week.periods if d >= first_day]
    before = current = forecast.chance(schedule)
    for _ in range(adds - len(added(schedule))):
        found = forecast.best(list(next_moves(schedule, candidates, days, way, keep)))
        if found is None or found[0] - current < SMALLEST_PLAN_STEP:
            break
        current, schedule = found
    return schedule, current - before


def backup_for(
    move: Move, schedule: Schedule, candidates: Sequence[PlayerOutlook], forecast: Forecast
) -> PlayerOutlook | None:
    """The next-best player for the same days, or None if going without is as good."""
    used = {player.player_id for player, _ in added(schedule)}
    others = [
        c
        for c in candidates
        if c.player_id not in used and any(c.can_play(ScoringPeriod(d)) for d in range(move.day, move.until))
    ]

    def instead(player: PlayerOutlook) -> Schedule:
        return tuple(
            tuple(replace(s, player=player) if s.player is move.add else s for s in spot) for spot in schedule
        )

    found = forecast.best([instead(c) for c in others])
    without = forecast.chance(only(schedule, lambda player, _: player is not move.add))
    if found is None or found[0] - without < SMALLEST_PLAN_STEP:
        return None
    return next(c for c in others if instead(c) == found[1])
