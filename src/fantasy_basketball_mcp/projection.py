"""Lineup- and games-aware team projections."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from .attendance import games_played_moments
from .constants import (
    COMPONENTS,
    DISPERSION,
    MINUTES_SPREAD,
    PICKUP_BOOST_PER_DAY,
    PICKUP_SPREAD_PER_DAY,
    RATE_ERROR,
    SHARED_RATE_ERROR,
)
from .lineup import optimal_starters
from .season import BEFORE_SEASON, DAYS_PER_WEEK, ScoringPeriod

# Component -> component -> covariance.
Covariance = Mapping[str, Mapping[str, float]]


def to_components(rates: Mapping[str, float]) -> dict[str, float] | None:
    """Split per-game averages into the box-score components we simulate."""
    if any(key not in rates for key in ("FGM", "FGA", "FTM", "FTA")):
        return None
    return {
        "2PM": max(rates["FGM"] - rates["3PM"], 0.0),
        "3PM": rates["3PM"],
        "FGMISS": max(rates["FGA"] - rates["FGM"], 0.0),
        "FTM": rates["FTM"],
        "FTMISS": max(rates["FTA"] - rates["FTM"], 0.0),
        **{c: rates[c] for c in ("REB", "AST", "STL", "BLK", "TO")},
    }


@dataclass(frozen=True)
class PlayerOutlook:
    """Everything the projection needs to know about one player."""

    player_id: int
    name: str
    slots: frozenset[str]
    components: Mapping[str, float]
    value: float  # z-score total, used to decide who starts and who is dropped
    game_periods: frozenset[ScoringPeriod]  # days with a game still to play
    available_from: ScoringPeriod = BEFORE_SEASON  # first day the player can play
    missed_games: int = 0  # in a row, as of available_from; above 0 means likelier to sit
    on_ir: bool = False
    ruled_out: bool = False  # listed OUT, so ESPN allows a move to injured reserve
    category_values: Mapping[str, float] = field(default_factory=dict)  # z-scores that add up to ``value``

    @property
    def plays_again(self) -> bool:
        """False for a season-ending injury."""
        return any(self.can_play(d) for d in self.game_periods)

    def can_play(self, period: ScoringPeriod) -> bool:
        return period in self.game_periods and period >= self.available_from


@dataclass(frozen=True)
class TeamProjection:
    """A team's expected box-score components over some days, and how they vary.

    Two kinds of uncertainty grow differently with time. ``luck`` (hot nights,
    missed games) evens out, so it grows with the number of days. ``misjudged``
    (a player is simply better or worse than we think) is the same error every
    day, so it grows with the square.
    """

    mean: Mapping[str, float]
    luck: Covariance
    misjudged: Covariance
    games: Mapping[int, int]  # player id -> games they are available for
    starts: Mapping[int, int]  # player id -> games that make the lineup

    def covariance(self, a: str, b: str) -> float:
        return self.luck[a][b] + self.misjudged[a][b]

    def scaled(self, factor: float) -> "TeamProjection":
        """The same production rate over ``factor`` times as many days."""
        return replace(
            self,
            mean={c: v * factor for c, v in self.mean.items()},
            luck=_combine(lambda a, b: self.luck[a][b] * factor),
            misjudged=_combine(lambda a, b: self.misjudged[a][b] * factor**2),
        )

    def with_pickups(self, days: int) -> "TeamProjection":
        """Add what players picked up during the next ``days`` usually contribute."""
        if days <= 0:
            return self
        counted = min(days, DAYS_PER_WEEK)
        boost, spread = PICKUP_BOOST_PER_DAY * counted, PICKUP_SPREAD_PER_DAY * counted
        return replace(
            self,
            mean={c: v * (1 + boost) for c, v in self.mean.items()},
            luck=_combine(
                lambda a, b: (
                    self.luck[a][b]
                    + spread**2 * self.mean[a] * self.mean[b]
                    + (boost * self.mean[a] if a == b else 0.0)
                )
            ),
        )


def _combine(cell: Callable[[str, str], float]) -> Covariance:
    return {a: {b: cell(a, b) for b in COMPONENTS} for a in COMPONENTS}


def project_team(
    players: Iterable[PlayerOutlook],
    slot_counts: Mapping[str, int],
    periods: Sequence[ScoringPeriod],
    separate_weeks: bool = False,
) -> TeamProjection:
    """Fill the best legal lineup each day and add up what the starters produce.

    Assumes the manager sets that lineup every day, so a player only counts on
    days when they have a game, are available, and fit into a starting slot.
    Set ``separate_weeks`` when the result will be scaled down to one week.
    """
    ranked = sorted(players, key=lambda p: p.value, reverse=True)
    started: defaultdict[int, set[ScoringPeriod]] = defaultdict(set)
    games: Counter[int] = Counter()
    for period in periods:
        available = [p for p in ranked if p.can_play(period)]
        games.update(p.player_id for p in available)
        for player_id in optimal_starters([(p.player_id, p.slots) for p in available], slot_counts):
            started[player_id].add(period)

    contributions = [
        _contribution(p, started[p.player_id], separate_weeks) for p in ranked if started.get(p.player_id)
    ]
    return TeamProjection(
        mean={c: sum(mean[c] for mean, _, _ in contributions) for c in COMPONENTS},
        luck=_combine(lambda a, b: sum(luck[a][b] for _, luck, _ in contributions)),
        misjudged=_combine(lambda a, b: sum(wrong[a][b] for _, _, wrong in contributions)),
        games=dict(games),
        starts={player_id: len(days) for player_id, days in started.items()},
    )


def _contribution(
    player: PlayerOutlook, starts: set[ScoringPeriod], separate_weeks: bool
) -> tuple[Mapping[str, float], Covariance, Covariance]:
    """One player's ``(mean, luck, misjudged)`` over their starts."""
    # Every game from now on, not just this matchup's: today's injury matters less by then.
    games = sorted(d for d in player.game_periods if player.can_play(d) and d <= max(starts))
    played, played_variance = games_played_moments(games, starts, player.missed_games, separate_weeks)
    rate = player.components

    def luck(a: str, b: str) -> float:
        together = rate[a] * rate[b]
        shared = together * (played * MINUTES_SPREAD**2 + played_variance)
        if a != b:
            return shared
        # Spread left over once minutes are accounted for.
        own = max(DISPERSION[a] * rate[a] - MINUTES_SPREAD**2 * together, 0.5 * rate[a])
        return shared + played * own

    def misjudged(a: str, b: str) -> float:
        error = RATE_ERROR[a] ** 2 if a == b else SHARED_RATE_ERROR**2
        return played**2 * rate[a] * rate[b] * error

    return {c: played * rate[c] for c in COMPONENTS}, _combine(luck), _combine(misjudged)
