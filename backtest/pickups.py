"""Would the suggested pickups have helped? Replays one add/drop per past matchup.

    uv run python backtest/pickups.py

Uses the app's real ranking, then scores the swap with what the players really did.
Takes about two minutes. Assumes every claim succeeds.
"""

import itertools
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace

from fantasy_basketball_mcp.constants import PICKUP_SIMULATIONS, WORTHWHILE_PICKUP_GAIN
from fantasy_basketball_mcp.lineup import optimal_starters
from fantasy_basketball_mcp.projection import PlayerOutlook, project_team, to_components
from fantasy_basketball_mcp.ranking import Week, rank_pickups, shortlist, swap_in
from fantasy_basketball_mcp.simulation import sample_weeks
from fantasy_basketball_mcp.valuation import Baseline
from history import (
    BENCH_SLOTS,
    STAT_IDS,
    Box,
    add_up,
    average,
    known_rates,
    league,
    missed_in_a_row,
    players,
    scored,
    seasons_from_command_line,
)
from replay import (
    BENCHED,
    FIRST_MATCHUP,
    LATE_DAYS,
    LOOKS_INJURED,
    WORKERS,
    league_baseline,
    margin_of_error,
    outcome,
    outlooks,
)

RECENTLY_DROPPED_DAYS = 2  # such players would still be on waivers
MIN_RECENT_GAMES = 3


@dataclass(frozen=True)
class Trial:
    """One team in one matchup: wins and categories gained by each way of choosing a pickup."""

    key: str
    when: str
    promised: float  # the tool's simulated gain, before shrinking
    tool: tuple[float, float]
    hottest: tuple[float, float]


def available(season: int, days: list[int], baseline: Baseline) -> list[PlayerOutlook]:
    """Healthy players nobody had owned for a couple of days."""
    past = league(season)
    window = range(days[0] - RECENTLY_DROPPED_DAYS, days[0] + 1)
    owned = {pid for d in window for roster in past.lineups.get(d, {}).values() for pid, _ in roster}
    result = []
    for pid, player in players(season).items():
        rates = known_rates(player, days[0])
        played_before = any(d < days[0] for d in player.games)
        if pid in owned or not rates or not played_before or missed_in_a_row(player, days[0]):
            continue
        games = frozenset(d for d in days if d in player.games)
        if games:
            result.append(
                PlayerOutlook(pid, str(pid), player.slots, to_components(rates), baseline.total(rates), games)
            )
    return result


def rated_like_the_app(roster: list[PlayerOutlook], days: list[int]) -> list[PlayerOutlook]:
    """Injured players keep their real rating and sit out the matchup.

    ``replay`` marks them down so they start last. Here that would let a pickup "drop" an injured star.
    """
    return [
        replace(p, value=p.value + BENCHED, available_from=days[-1] + 1)
        if p.missed_games >= LOOKS_INJURED
        else p
        for p in roster
    ]


def recent_rating(season: int, pid: int, today: int, baseline: Baseline) -> float:
    """The "who is hot" rating that get_free_agents sorts by."""
    boxes = [b for d, b in players(season)[pid].games.items() if today - 15 <= d < today and b["MIN"] > 0]
    return baseline.total(average(boxes)) if len(boxes) >= MIN_RECENT_GAMES else float("-inf")


def really_scored(season: int, roster: Sequence[PlayerOutlook], days: list[int]) -> list[Box]:
    """Box scores from the best lineup each night, benching players who sat out."""
    logs, ranked = players(season), sorted(roster, key=lambda p: p.value, reverse=True)
    boxes = []
    for day in days:
        playing = [
            (p.player_id, p.slots)
            for p in ranked
            if day in p.game_periods and logs[p.player_id].games[day]["MIN"] > 0
        ]
        starters = optimal_starters(playing, league(season).slot_counts)
        boxes += [logs[pid].games[day] for pid in starters]
    return boxes


def category_lead(mine: Box, theirs: Box, categories: Sequence[str]) -> float:
    return sum(outcome(mine, theirs, (c,)) for c in categories)


@dataclass(frozen=True)
class Situation:
    """One team part-way through, or at the start of, a past matchup."""

    key: str  # the same for both teams, whose results are related
    when: str
    season: int
    team: int
    roster: list[PlayerOutlook]
    pool: list[PlayerOutlook]  # everyone who could be added
    candidates: tuple[PlayerOutlook, ...]  # the ones the app would try
    hottest: list[PlayerOutlook]  # the same pool, best recent games first
    week: Week
    days: list[int]  # still to play
    started: list[Box]  # my starters' games so far
    rival_final: Box

    def result(self, roster: Sequence[PlayerOutlook]) -> tuple[float, float]:
        """Win (1, 0.5 or 0) and category lead, had this been the roster for the days left."""
        total = add_up(self.started + really_scored(self.season, roster, self.days))
        categories = league(self.season).categories
        return outcome(total, self.rival_final, categories), category_lead(
            total, self.rival_final, categories
        )


def situations(season: int, matchup: int) -> Iterator[Situation]:
    """Both teams in every game of a matchup, at its start and with a few days left."""
    past, logs = league(season), players(season)
    all_days = past.matchup_days[matchup]
    for when, days in (("full week", all_days), (f"{LATE_DAYS} days left", all_days[-LATE_DAYS:])):
        baseline = league_baseline(season, days[0])
        pool = available(season, days, baseline)
        candidates = shortlist(pool, days, baseline.total(dict.fromkeys(STAT_IDS, 0.0)))
        recent = {p.player_id: recent_rating(season, p.player_id, days[0], baseline) for p in pool}
        hottest = sorted(pool, key=lambda p: recent[p.player_id], reverse=True)
        done = [d for d in all_days if d < days[0]]
        for game in (m for m in past.matchups if m["matchup"] == matchup):
            for me, them in (game["teams"], game["teams"][::-1]):
                rival = project_team(
                    outlooks(season, them["team"], days, baseline), past.slot_counts, days
                ).with_pickups(len(days))
                banked, theirs = (scored(season, side["team"], done) for side in (me, them))
                yield Situation(
                    key=f"{season}-{matchup}-{game['teams'][0]['team']}",
                    when=when,
                    season=season,
                    team=me["team"],
                    roster=rated_like_the_app(outlooks(season, me["team"], days, baseline), days),
                    pool=pool,
                    candidates=candidates,
                    hottest=hottest,
                    week=Week(
                        sample_weeks(rival, f"team-{them['team']}", theirs, PICKUP_SIMULATIONS),
                        banked,
                        days,
                        past.slot_counts,
                        past.categories,
                        f"team-{me['team']}",
                        PICKUP_SIMULATIONS,
                    ),
                    days=days,
                    started=[
                        logs[pid].games[d]
                        for d in done
                        for pid, slot in past.lineups[d].get(me["team"], [])
                        if slot not in BENCH_SLOTS and pid in logs and d in logs[pid].games
                    ],
                    rival_final=them["final"],
                )


def replay_pickups(season: int, matchup: int) -> list[Trial]:
    trials = []
    for now in situations(season, matchup):
        roster, stay = now.roster, now.result(now.roster)
        ranked = rank_pickups(roster, now.candidates, now.week, len(roster))
        weakest = min(roster, key=lambda p: p.value)
        picked = now.result(swap_in(roster, ranked[0])) if ranked else stay
        hot = now.result([*(p for p in roster if p is not weakest), now.hottest[0]])
        trials.append(
            Trial(
                now.key,
                now.when,
                ranked[0].simulated_gain if ranked else 0.0,
                (picked[0] - stay[0], picked[1] - stay[1]),
                (hot[0] - stay[0], hot[1] - stay[1]),
            )
        )
    return trials


def show(name: str, trials: list[Trial], value: Callable[[Trial], tuple[float, float]]) -> None:
    wins, cats = (margin_of_error([(t.key, value(t)[i]) for t in trials]) for i in (0, 1))
    print(f"  {name:34} wins {wins[0]:+.1%} ±{wins[1]:.1%}   categories {cats[0]:+.2f} ±{cats[1]:.2f}")


def main() -> None:
    jobs = [
        (s, mp)
        for s in seasons_from_command_line("league", __doc__)
        for mp in league(s).matchup_days
        if mp >= FIRST_MATCHUP
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        trials = list(itertools.chain.from_iterable(pool.map(replay_pickups, *zip(*jobs, strict=True))))
    print("Real change from one pickup, against making no move. ± is the 95% margin.")
    for when in dict.fromkeys(t.when for t in trials):
        group = [t for t in trials if t.when == when]
        print(f"\n{when}: {len(group)} teams")
        show("suggested pickup", group, lambda t: t.tool)
        show("hottest player, last 15 days", group, lambda t: t.hottest)
        show(
            "suggested minus hottest",
            group,
            lambda t: (t.tool[0] - t.hottest[0], t.tool[1] - t.hottest[1]),
        )
    bar = WORTHWHILE_PICKUP_GAIN
    print(f"\nBy simulated gain (the app calls {bar:.0%} or more worth a move)")
    for name, group in (
        ("below the bar", [t for t in trials if t.promised < bar]),
        ("at or above it", [t for t in trials if t.promised >= bar]),
    ):
        show(f"{name} ({len(group)})", group, lambda t: t.tool)
    kept = sum(t.tool[0] for t in trials) / sum(t.promised for t in trials)
    print(f"\nShare of the simulated gain that was real (PICKUP_GAIN_KEPT): {kept:.2f}")


if __name__ == "__main__":
    main()
