"""Did the pickups teams really made help them win? Takes them away, then adds them back one at a time.

    uv run python backtest/real_pickups.py

Both versions set the best lineup each day and score it with what the players really did. The rival keeps its pickups.
Takes a few seconds.
"""

import itertools
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import cache, lru_cache
from statistics import correlation, fmean

from fantasy_basketball_mcp.lineup import optimal_starters
from history import (
    BENCH_SLOTS,
    IR_SLOT,
    STAT_IDS,
    Box,
    add_up,
    average,
    known_rates,
    league,
    players,
    seasons_from_command_line,
)
from pickups import available, category_lead
from replay import WORKERS, league_baseline, margin_of_error, outcome

FIRST_MATCHUP = 2  # the first one with a day before it to compare rosters against
MIN_LATER_GAMES = 5  # to judge a player by the rest of the season
UNRATED = -99.0  # nothing known about the player yet, so they start last


@dataclass(frozen=True)
class Change:
    """One roster change. A pickup takes the spot of whoever was dropped for it."""

    day: int
    add: int | None
    drop: int | None
    is_pickup: bool  # False for trades


@dataclass(frozen=True)
class Week:
    """One team's matchup. ``wins`` and ``categories`` are the result with 0, 1, 2... pickups restored."""

    key: str
    season: int
    matchup: int
    team: int
    wins: tuple[float, ...]
    categories: tuple[float, ...]
    really_won: float
    rule_won: float  # with the top-rated available players instead of the manager's choices
    nobody_moved: float  # if the rival had made no pickups either
    rival_pickups: int
    extra_starts: int
    later_ratings: tuple[tuple[float, float], ...]  # (added, dropped) over the rest of the season

    @property
    def pickups(self) -> int:
        return len(self.wins) - 1

    @property
    def gain(self) -> float:
        return self.wins[-1] - self.wins[0]


def roster_changes(season: int, team: int, days: Sequence[int]) -> tuple[frozenset[int], list[Change]]:
    """The roster on the eve of the matchup, and what changed on each day of it."""
    lineups = league(season).lineups

    def owned(day: int, mine: bool = True) -> set[int]:
        return {pid for t, roster in lineups[day].items() if (t == team) is mine for pid, _ in roster}

    start = before = owned(days[0] - 1)
    changes: list[Change] = []
    dropped: list[int] = []  # waiting to be matched with a pickup
    for day in days:
        now = owned(day)
        arrived, left = sorted(now - before), sorted(before - now)
        traded_in = [p for p in arrived if p in owned(day - 1, mine=False)]
        traded_out = [p for p in left if traded_in and p in owned(day, mine=False)]
        changes += [Change(day, p, None, False) for p in traded_in]
        changes += [Change(day, None, p, False) for p in traded_out]
        dropped += [p for p in left if p not in traded_out]
        changes += [
            Change(day, p, dropped.pop(0) if dropped else None, True) for p in arrived if p not in traded_in
        ]
        before = now
    return frozenset(start), changes


@cache
def rating(season: int, pid: int, today: int) -> float:
    player = players(season).get(pid)
    rates = known_rates(player, today) if player else None
    return league_baseline_for(season, today).total(rates) if rates else UNRATED


league_baseline_for = lru_cache(maxsize=None)(league_baseline)


@cache
def active_spots(season: int) -> int:
    """Starters plus bench: the most common roster size."""
    sizes = Counter(
        sum(slot != IR_SLOT for _, slot in roster)
        for teams in league(season).lineups.values()
        for roster in teams.values()
    )
    return sizes.most_common(1)[0][0]


def play_week(
    season: int, team: int, days: Sequence[int], start: frozenset[int], changes: Sequence[Change], keep: int
) -> tuple[Box, int]:
    """Category totals and starts with only the first ``keep`` pickups."""
    allowed = {id(c) for c in [c for c in changes if c.is_pickup][:keep]}
    roster, boxes = set(start), []
    for day in days:
        fresh = set()
        for change in (c for c in changes if c.day == day and (not c.is_pickup or id(c) in allowed)):
            roster = (roster - {change.drop}) | ({change.add} if change.add is not None else set())
            fresh |= {change.add} if change.is_pickup else set()
        boxes += _best_lineup(season, team, day, days[0], roster, fresh)
    return add_up(boxes), len(boxes)


def _best_lineup(
    season: int, team: int, day: int, today: int, roster: set[int], fresh: set[int | None]
) -> list[Box]:
    logs, slots = players(season), dict(league(season).lineups[day].get(team, []))
    active = [p for p in roster if slots.get(p) != IR_SLOT]
    ranked = sorted(active, key=lambda p: rating(season, p, today), reverse=True)[: active_spots(season)]
    playing = [
        (p, logs[p].slots)
        for p in ranked
        if p in logs
        and day in logs[p].games
        and logs[p].games[day]["MIN"] > 0
        # Added after tip-off, so that game never counted for the team.
        and not (p in fresh and slots.get(p) in BENCH_SLOTS)
    ]
    return [logs[p].games[day] for p in optimal_starters(playing, league(season).slot_counts)]


@cache
def best_available(season: int, day: int, last: int) -> tuple[int, ...]:
    """Unowned healthy players, by rating times games left."""
    days, baseline = list(range(day, last + 1)), league_baseline_for(season, day)
    worthless = baseline.total(dict.fromkeys(STAT_IDS, 0.0))
    pool = available(season, days, baseline)
    return tuple(
        p.player_id
        for p in sorted(pool, key=lambda p: (p.value - worthless) * len(p.game_periods), reverse=True)
    )


def follow_the_rule(season: int, changes: Sequence[Change], last: int) -> list[Change]:
    """The same moves on the same days, but always adding the top-rated available player."""
    swapped: dict[int | None, int | None] = {}
    result = []
    for change in changes:
        add = change.add
        if change.is_pickup:
            choices = best_available(season, change.day, last)
            add = next((p for p in choices if p not in swapped.values()), change.add)
        result.append(Change(change.day, add, swapped.get(change.drop, change.drop), change.is_pickup))
        if change.is_pickup:
            swapped = {**swapped, change.add: add}
    return result


def later_ratings(season: int, changes: Sequence[Change], today: int) -> tuple[tuple[float, float], ...]:
    def later(pid: int | None, day: int) -> float | None:
        player = players(season).get(pid) if pid is not None else None
        boxes = [b for d, b in player.games.items() if d >= day and b["MIN"] > 0] if player else []
        rates = average(boxes) if len(boxes) >= MIN_LATER_GAMES else None
        return league_baseline_for(season, today).total(rates) if rates else None

    both = ((later(c.add, c.day), later(c.drop, c.day)) for c in changes if c.is_pickup)
    return tuple((added, dropped) for added, dropped in both if added is not None and dropped is not None)


def replay_weeks(season: int, matchup: int) -> list[Week]:
    past = league(season)
    days, cats = past.matchup_days[matchup], past.categories
    weeks = []
    for game in (m for m in past.matchups if m["matchup"] == matchup):
        ids = [side["team"] for side in game["teams"]]
        finals = [side["final"] for side in game["teams"]]
        moves = {t: roster_changes(season, t, days) for t in ids}
        made = {t: sum(c.is_pickup for c in changes) for t, (_, changes) in moves.items()}
        played = {t: [play_week(season, t, days, *moves[t], k) for k in range(made[t] + 1)] for t in ids}
        for side, me in enumerate(ids):
            them = ids[1 - side]
            start, changes = moves[me]
            rival = played[them][-1][0]
            rule = play_week(season, me, days, start, follow_the_rule(season, changes, days[-1]), made[me])
            weeks.append(
                Week(
                    key=f"{season}-{matchup}-{ids[0]}",
                    season=season,
                    matchup=matchup,
                    team=me,
                    wins=tuple(outcome(total, rival, cats) for total, _ in played[me]),
                    categories=tuple(category_lead(total, rival, cats) for total, _ in played[me]),
                    really_won=outcome(finals[side], finals[1 - side], cats),
                    rule_won=outcome(rule[0], rival, cats),
                    nobody_moved=outcome(played[me][0][0], played[them][0][0], cats),
                    rival_pickups=made[them],
                    extra_starts=played[me][-1][1] - played[me][0][1],
                    later_ratings=later_ratings(season, changes, days[0]),
                )
            )
    return weeks


def show(name: str, weeks: Sequence[Week], value: Callable[[Week], float]) -> None:
    change, margin = margin_of_error([(w.key, value(w)) for w in weeks])
    print(f"  {name:44} {change:+.1%} ±{margin:.1%}   ({len(weeks)} weeks)")


def report(weeks: Sequence[Week]) -> None:
    same = fmean(w.wins[-1] == w.really_won for w in weeks)
    print(f"{len(weeks)} team-weeks. The replay picks the real winner {same:.0%} of the time.")
    movers = [w for w in weeks if w.pickups]
    print("\nChange in win rate. ± is the 95% margin.")
    for k in range(1, max(w.pickups for w in movers) + 1):
        show(f"pickup {k}", [w for w in movers if w.pickups >= k], lambda w, k=k: w.wins[k] - w.wins[k - 1])
    show("all pickups", movers, lambda w: w.gain)
    for season in sorted({w.season for w in movers}):
        show(f"  {season}", [w for w in movers if w.season == season], lambda w: w.gain)
    show("a simple rule's picks instead", movers, lambda w: w.rule_won - w.wins[0])
    show("manager's picks minus the rule's", movers, lambda w: w.wins[-1] - w.rule_won)
    busier = [w for w in movers if w.pickups > w.rival_pickups]
    show("busier than the rival, against nobody moving", busier, lambda w: w.wins[-1] - w.nobody_moved)

    print(
        f"\nWon {fmean(w.wins[-1] for w in movers):.0%} with pickups, {fmean(w.wins[0] for w in movers):.0%} without"
    )
    better, worse = fmean(w.gain > 0 for w in movers), fmean(w.gain < 0 for w in movers)
    print(f"Result improved in {better:.0%} of weeks, got worse in {worse:.0%}")
    print(f"Extra starts per week: {fmean(w.extra_starts for w in movers):.1f}")
    later = [pair for w in movers for pair in w.later_ratings]
    print(f"Dropped player was better for the rest of the season: {fmean(d > a for a, d in later):.0%}")
    report_managers(weeks)


def report_managers(weeks: Sequence[Week]) -> None:
    by_team: dict[tuple[int, int], list[Week]] = defaultdict(list)
    for week in weeks:
        by_team[week.season, week.team].append(week)
    teams = sorted(by_team.values(), key=lambda team: fmean(w.pickups for w in team))
    third = len(teams) // 3
    print("\nBy how active the team was that season")
    for name, group in (
        ("least active third", teams[:third]),
        ("middle third", teams[third : 2 * third]),
        ("most active third", teams[2 * third :]),
    ):
        show(name, [w for team in group for w in team], lambda w: w.gain)

    def gain(team: Sequence[Week], odd: bool) -> float:
        return fmean(w.categories[-1] - w.categories[0] for w in team if w.matchup % 2 == odd)

    repeat = correlation([gain(t, True) for t in teams], [gain(t, False) for t in teams])
    print(
        f"Does a team's gain in odd weeks predict even weeks? Correlation {repeat:.2f} (1 = fully, 0 = not at all)"
    )


def main() -> None:
    jobs = [
        (s, mp)
        for s in seasons_from_command_line("league", __doc__)
        for mp in league(s).matchup_days
        if mp >= FIRST_MATCHUP
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        report(list(itertools.chain.from_iterable(pool.map(replay_weeks, *zip(*jobs, strict=True)))))


if __name__ == "__main__":
    main()
