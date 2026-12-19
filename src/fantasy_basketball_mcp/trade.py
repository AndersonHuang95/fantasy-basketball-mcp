"""What a roster change is worth over the rest of the season.

A move is worth what it does to a team's chance of winning a typical matchup,
not the sum of the players' ratings. The full roster is projected before and
after, including the player someone must cut or the free agent who fills a
spot, against every team not involved.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace

from .constants import MEANINGFUL_WIN_PROB_DELTA, SIMULATIONS
from .projection import PlayerOutlook, project_team
from .season import ScoringPeriod
from .simulation import MatchupOdds, Totals, average_odds, matchup_odds, sample_weeks


@dataclass(frozen=True)
class RosterRules:
    """What every team in the league has to fit into."""

    slot_counts: Mapping[str, int]  # starting slots
    active_spots: int  # starting + bench
    ir_spots: int


@dataclass(frozen=True)
class TimeFrame:
    """A stretch of the season, such as the playoffs, judged by its typical matchup."""

    name: str
    periods: tuple[ScoringPeriod, ...]
    matchup_days: int


@dataclass(frozen=True)
class RosterFit:
    """A roster adjusted to exactly fill its active spots, now and as injured players return."""

    players: tuple[PlayerOutlook, ...]
    dropped: tuple[PlayerOutlook, ...] = ()
    added: tuple[PlayerOutlook, ...] = ()
    dropped_later: tuple[tuple[PlayerOutlook, PlayerOutlook], ...] = ()  # (who goes, who they make room for)


@dataclass(frozen=True)
class SideResult:
    """What a move does to one team in one time frame."""

    before: MatchupOdds
    after: MatchupOdds

    @property
    def win_delta(self) -> float:
        return self.after.win_share - self.before.win_share


def fit_roster(
    players: Sequence[PlayerOutlook],
    rules: RosterRules,
    free_agents: Sequence[PlayerOutlook],
    today: ScoringPeriod,
) -> RosterFit:
    """Make a roster legal: cut the weakest players if over the limit, add free agents if under.

    A player on injured reserve keeps that spot until they are due back. Then they
    need an active one, and whoever is weakest on that day is dropped. Someone out
    for the season is the first to go, however good.
    """

    def worth(player: PlayerOutlook) -> tuple[bool, float]:
        return player.plays_again, player.value

    waiting = sorted(
        (p for p in players if p.on_ir and p.available_from > today), key=lambda p: p.available_from
    )
    ranked = sorted((p for p in players if p not in waiting), key=worth, reverse=True)
    active, dropped = ranked[: rules.active_spots], tuple(ranked[rules.active_spots :])
    owned = {p.player_id for p in players}
    best_available = sorted(
        (p for p in free_agents if p.player_id not in owned), key=lambda p: p.value, reverse=True
    )
    added = tuple(best_available[: rules.active_spots - len(active)])
    active = [*active, *added]

    gone: list[PlayerOutlook] = []
    dropped_later = []
    for returning in waiting:
        active = [*active, returning]
        if len(active) <= rules.active_spots or not any(
            d >= returning.available_from for d in returning.game_periods
        ):
            continue
        weakest = min(active, key=worth)
        active = [p for p in active if p is not weakest]
        day = returning.available_from
        gone.append(replace(weakest, game_periods=frozenset(d for d in weakest.game_periods if d < day)))
        dropped_later.append((weakest, returning))
    return RosterFit((*active, *gone), dropped, added, tuple(dropped_later))


def swap(
    roster: Sequence[PlayerOutlook],
    outgoing: Sequence[PlayerOutlook],
    incoming: Sequence[PlayerOutlook],
    ir_spots: int,
) -> tuple[PlayerOutlook, ...]:
    """The roster after sending ``outgoing`` and receiving ``incoming``.

    An incoming player who is ruled out goes to injured reserve if a spot is
    free, longest absence first. Everyone else needs an active spot.
    """
    gone = {p.player_id for p in outgoing}
    kept = tuple(p for p in roster if p.player_id not in gone)
    free = max(0, ir_spots - sum(p.on_ir for p in kept))
    hurt = sorted((p for p in incoming if p.ruled_out), key=lambda p: p.available_from, reverse=True)
    stashed = {p.player_id for p in hurt[:free]}
    return kept + tuple(replace(p, on_ir=p.player_id in stashed) for p in incoming)


class SeasonModel:
    """Chances of winning a typical matchup in one time frame, against the rest of the league.

    Rivals are simulated once and reused, since most questions compare several
    versions of one team with the same opponents.
    """

    def __init__(
        self,
        rosters: Mapping[int, RosterFit],
        rules: RosterRules,
        frame: TimeFrame,
        categories: Sequence[str],
        simulations: int = SIMULATIONS,
    ) -> None:
        if not frame.periods:
            raise ValueError("No days left in the season to judge this over.")
        self._rosters = rosters
        self._rules = rules
        self._categories = categories
        self._simulations = simulations
        self.frame = frame
        self._rivals: dict[int, list[Totals]] = {}

    def odds(
        self, team_id: int, fit: RosterFit, exclude: Collection[int] = (), punted: Collection[str] = ()
    ) -> MatchupOdds:
        """``fit`` as team ``team_id``, against the average team outside ``exclude``."""
        mine = self._simulate(team_id, fit)
        rivals = [tid for tid in self._rosters if tid != team_id and tid not in exclude]
        if not rivals:
            raise ValueError("This needs at least one team outside the deal to compare against.")
        return average_odds(
            [matchup_odds(mine, self._rival(tid), self._categories, punted) for tid in rivals]
        )

    def _rival(self, team_id: int) -> list[Totals]:
        if team_id not in self._rivals:
            self._rivals[team_id] = self._simulate(team_id, self._rosters[team_id])
        return self._rivals[team_id]

    def _simulate(self, team_id: int, fit: RosterFit) -> list[Totals]:
        days = self.frame.matchup_days
        season = project_team(fit.players, self._rules.slot_counts, self.frame.periods, separate_weeks=True)
        typical = season.scaled(days / len(self.frame.periods)).with_pickups(days)
        # The same seed before and after a move, so the difference is the move and not luck.
        return sample_weeks(typical, seed=f"team-{team_id}", simulations=self._simulations)


def verdict(mine: SideResult, partner: SideResult) -> str:
    """One plain sentence on who benefits."""

    def direction(result: SideResult) -> int:
        if abs(result.win_delta) < MEANINGFUL_WIN_PROB_DELTA:
            return 0
        return 1 if result.win_delta > 0 else -1

    outcomes = {
        (1, 1): "Helps both teams: a realistic offer.",
        (1, 0): "Helps you and is too close to call for the partner: plausible offer.",
        (
            1,
            -1,
        ): "Helps you but hurts the partner: expect a rejection unless they value these players differently.",
        (0, 1): "Too close to call for you and helps the partner: ask for more.",
        (0, 0): "Too close to call for both teams.",
        (0, -1): "Too close to call for you and hurts the partner: little reason for either side to do it.",
        (-1, 1): "Hurts you and helps the partner: decline or counter.",
        (-1, 0): "Hurts you and is too close to call for the partner: decline.",
        (-1, -1): "Hurts both teams: decline.",
    }
    return outcomes[direction(mine), direction(partner)]
