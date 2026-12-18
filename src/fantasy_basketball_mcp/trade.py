"""Two-sided trade evaluation.

A trade is worth what it does to each team's chance of winning a typical week
for the rest of the season, not the sum of the players' ratings. Each side's
full roster is projected before and after, including the player they must cut
or the free agent they would add, against every team not in the deal.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from .constants import MEANINGFUL_WIN_PROB_DELTA, SIMULATIONS
from .projection import PlayerOutlook, project_team
from .season import DAYS_PER_WEEK, ScoringPeriod
from .simulation import MatchupOdds, Totals, average_odds, matchup_odds, sample_weeks


@dataclass(frozen=True)
class RosterFit:
    """A roster adjusted to exactly fill its active spots."""

    players: tuple[PlayerOutlook, ...]
    dropped: tuple[PlayerOutlook, ...] = ()
    added: tuple[PlayerOutlook, ...] = ()


@dataclass(frozen=True)
class SideResult:
    """What the trade does to one team."""

    before: MatchupOdds
    after: MatchupOdds
    dropped: tuple[PlayerOutlook, ...]
    added: tuple[PlayerOutlook, ...]

    @property
    def win_delta(self) -> float:
        return self.after.win_share - self.before.win_share


def fit_roster(
    players: Sequence[PlayerOutlook], roster_spots: int, free_agents: Sequence[PlayerOutlook]
) -> RosterFit:
    """Cut the least valuable players if over the limit; add free agents if under.

    Injured-reserve players keep their own spot and are never cut here.
    """
    active = sorted((p for p in players if not p.on_ir), key=lambda p: p.value, reverse=True)
    reserve = tuple(p for p in players if p.on_ir)
    kept, dropped = tuple(active[:roster_spots]), tuple(active[roster_spots:])
    owned = {p.player_id for p in players}
    best_available = sorted(
        (p for p in free_agents if p.player_id not in owned), key=lambda p: p.value, reverse=True
    )
    added = tuple(best_available[: roster_spots - len(kept)])
    return RosterFit(kept + added + reserve, dropped, added)


def swap(
    roster: Sequence[PlayerOutlook], outgoing: Sequence[PlayerOutlook], incoming: Sequence[PlayerOutlook]
) -> tuple[PlayerOutlook, ...]:
    """The roster after sending ``outgoing`` and receiving ``incoming``.

    Incoming players take an active spot even if they were on the other team's
    injured reserve, since this team may not have an IR spot free.
    """
    gone = {p.player_id for p in outgoing}
    kept = tuple(p for p in roster if p.player_id not in gone)
    return kept + tuple(replace(p, on_ir=False) for p in incoming)


def evaluate_two_sided(
    rosters: Mapping[int, Sequence[PlayerOutlook]],
    my_id: int,
    partner_id: int,
    give: Sequence[PlayerOutlook],
    receive: Sequence[PlayerOutlook],
    free_agents: Sequence[PlayerOutlook],
    slot_counts: Mapping[str, int],
    roster_spots: int,
    periods: Sequence[ScoringPeriod],
    categories: Sequence[str],
    simulations: int = SIMULATIONS,
) -> tuple[SideResult, SideResult]:
    """Return ``(my side, partner's side)``."""
    if not periods:
        raise ValueError("No days left in the season to evaluate this trade over.")
    per_week = DAYS_PER_WEEK / len(periods)

    def simulate(team_id: int, players: Sequence[PlayerOutlook]) -> list[Totals]:
        weekly = (
            project_team(players, slot_counts, periods, separate_weeks=True)
            .scaled(per_week)
            .with_pickups(DAYS_PER_WEEK)
        )
        return sample_weeks(weekly, seed=f"team-{team_id}", simulations=simulations)

    rivals = [simulate(tid, players) for tid, players in rosters.items() if tid not in (my_id, partner_id)]
    if not rivals:
        raise ValueError("Evaluating a trade needs at least one team outside the deal to compare against.")

    def side(
        team_id: int, outgoing: Sequence[PlayerOutlook], incoming: Sequence[PlayerOutlook]
    ) -> SideResult:
        before = fit_roster(rosters[team_id], roster_spots, free_agents)
        after = fit_roster(swap(rosters[team_id], outgoing, incoming), roster_spots, free_agents)

        def odds(fit: RosterFit) -> MatchupOdds:
            samples = simulate(team_id, fit.players)
            return average_odds([matchup_odds(samples, rival, categories) for rival in rivals])

        return SideResult(odds(before), odds(after), after.dropped, after.added)

    return side(my_id, give, receive), side(partner_id, receive, give)


def verdict(mine: SideResult, partner: SideResult) -> str:
    """One plain sentence on who benefits."""

    def direction(result: SideResult) -> int:
        if abs(result.win_delta) < MEANINGFUL_WIN_PROB_DELTA:
            return 0
        return 1 if result.win_delta > 0 else -1

    outcomes = {
        (1, 1): "Helps both teams: a realistic offer.",
        (1, 0): "Helps you and is roughly neutral for the partner: plausible offer.",
        (
            1,
            -1,
        ): "Helps you but hurts the partner: expect a rejection unless they value these players differently.",
        (0, 1): "Roughly neutral for you and helps the partner: ask for more.",
        (0, 0): "Roughly neutral for both teams.",
        (0, -1): "Roughly neutral for you and hurts the partner: little reason for either side to do it.",
        (-1, 1): "Hurts you and helps the partner: decline or counter.",
        (-1, 0): "Hurts you and is roughly neutral for the partner: decline.",
        (-1, -1): "Hurts both teams: decline.",
    }
    return outcomes[direction(mine), direction(partner)]
