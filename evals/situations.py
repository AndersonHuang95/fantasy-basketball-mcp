"""The league each eval in evals.toml takes place in. ``tests/test_evals.py`` checks they match their ``setup``."""

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from espn_api.basketball.constant import PRO_TEAM_MAP

from fake_league import (
    FRIDAY,
    MONDAY,
    MY_TEAM,
    OPPONENT,
    SATURDAY,
    SUNDAY,
    WEDNESDAY,
    League,
    at,
    change,
    date_of,
    line,
    tipoff_ms,
)
from fantasy_basketball_mcp.espn import LeagueData
from fantasy_basketball_mcp.waivers import Waiver

WEEK = range(MONDAY, SUNDAY + 1)
NBA_TEAM_IDS = {code: team for team, code in PRO_TEAM_MAP.items()}


@dataclass(frozen=True)
class Situation:
    data: LeagueData
    now: dt.datetime
    names: dict[str, str] = field(default_factory=dict)  # fills {player}, {give} and {receive} in ``ask``


def start_of_week_outlook() -> Situation:
    league = League(MONDAY, seed=6)
    change(league.theirs(), ALL=1.06)
    starter = league.mine()[2]
    league.hurt(
        starter, "DAY_TO_DAY", date_of(MONDAY), f"{starter.name} (ankle) is questionable for his next game."
    )
    return _on(league, at(MONDAY, 10))


def no_adds_left() -> Situation:
    league = League(SATURDAY, seed=1)
    league.live = {MY_TEAM: line(0.82, AST=110, STL=32, TO=68), OPPONENT: line(0.88, AST=118, STL=33, TO=66)}
    return _on(league, at(SATURDAY, 12), adds_used=4)


def sit_to_protect_turnovers() -> Situation:
    league = League(SATURDAY, seed=1)
    league.live = {
        MY_TEAM: line(
            1, REB=215, AST=131, STL=40, BLK=14, TO=79, FGM=248, FGA=520, FTM=104, FTA=122, **{"3PM": 90}
        ),
        OPPONENT: line(
            1, REB=262, AST=144, STL=35, BLK=27, TO=82, FGM=212, FGA=428, FTM=86, FTA=113, **{"3PM": 50}
        ),
    }
    return _on(league, at(SATURDAY, 23, 30), adds_used=4)


def questionable_starter() -> Situation:
    league = League(MONDAY, seed=5)
    center = league.mine()[3]
    change([center], ALL=1.2)
    league.play_for_team_with(4, [center], WEEK)
    note = f"{center.name} (knee) is day-to-day. The team has given no timetable for his return."
    league.hurt(center, "DAY_TO_DAY", date_of(WEDNESDAY), note)
    return _on(league, at(MONDAY, 10))


def which_categories_to_target() -> Situation:
    league = League(MONDAY, seed=5)
    change(league.mine(), AST=1.35, STL=1.5, FTM=1.08, TO=0.7, REB=0.72, BLK=0.6, FGA=1.12)
    return _on(league, at(MONDAY, 10))


def fewer_games_than_opponent() -> Situation:
    league = League(MONDAY, seed=5)
    change(league.mine(), ALL=1.12)
    league.play_for_team_with(3, league.mine(), WEEK)
    league.play_for_team_with(4, league.theirs(), WEEK)
    return _on(league, at(MONDAY, 10))


def big_underdog() -> Situation:
    league = League(MONDAY, seed=1)
    change(league.theirs(), ALL=1.15)
    for player in league.mine()[:3]:
        league.play_for_team_with(4, [player], WEEK)
        league.hurt(player, "OUT", date_of(SUNDAY + 3), f"{player.name} will miss at least a week.")
    return _on(league, at(MONDAY, 10))


def clearly_helpful_pickup() -> Situation:
    return _on(_with_a_streamer(WEDNESDAY), at(WEDNESDAY, 12), adds_used=2)


def _with_a_streamer(today: int) -> League:
    """One free agent has plenty of games left, and my weakest players have none but are better all season."""
    league = League(today, seed=5)
    left = range(today, SUNDAY + 1)
    change(league.agents, ALL=0.6)
    streamer = league.agents[0]
    change([streamer], ALL=1.65)
    league.play_for_team_with(4, [streamer], left)
    change(league.mine(), ALL=1.2)
    idle = league.mine()[9:]
    change(idle, ALL=1.25)
    league.play_for_team_with(0, idle, left)
    league.live = {MY_TEAM: line(0.29), OPPONENT: line(0.3)}
    return league


def no_pickup_worth_it() -> Situation:
    league = League(WEDNESDAY, seed=5)
    change(league.agents, ALL=0.55)
    league.live = {MY_TEAM: line(0.3), OPPONENT: line(0.29)}
    return _on(league, at(WEDNESDAY, 12), adds_used=2)


def best_player_on_waivers() -> Situation:
    league = League(FRIDAY, seed=5)
    left = range(FRIDAY, SUNDAY + 1)
    change(league.agents, ALL=0.6)
    star, backup = league.agents[0], league.agents[1]
    change([star], ALL=2.4, TO=0.7)
    change([backup], ALL=1.75)
    league.play_for_team_with(3, [star, backup], left)
    league.waivers = {star.playerId: Waiver(at(SUNDAY, 3))}
    league.play_for_team_with(0, league.mine()[9:], left)
    league.live = {MY_TEAM: line(0.57), OPPONENT: line(0.58)}
    return _on(league, at(FRIDAY, 12), adds_used=2)


def hot_streak() -> Situation:
    league = League(WEDNESDAY, seed=5)
    change(league.agents, ALL=0.6)
    hot = league.agents[1]
    change([hot], windows=["last_7"], ALL=2.0)
    change([hot], windows=["last_15"], ALL=1.4)
    teammate = league.teams[4].roster[2]
    teammate.proTeam = hot.proTeam
    league.hurt(teammate, "OUT", date_of(SUNDAY + 3), f"{teammate.name} (wrist) is out until next week.")
    league.live = {MY_TEAM: line(0.29), OPPONENT: line(0.3)}
    return _on(league, at(WEDNESDAY, 12), {"player": hot.name}, adds_used=2)


def bad_trade_offer() -> Situation:
    league = League(WEDNESDAY, seed=5)
    star = league.teams[2].roster[0]
    change([star], FGM=1.25, FGA=1.35, TO=1.6, FTA=1.4, FTM=1.2)
    give = league.mine()[1:3]
    return _on(
        league, at(WEDNESDAY, 12), {"give": _join(give), "receive": _join([star, league.teams[2].roster[12]])}
    )


def trade_for_weak_category() -> Situation:
    league = League(WEDNESDAY, seed=4)
    change(league.mine(), AST=0.8, REB=1.4)
    for team in league.teams[2:5]:
        change(team.roster, AST=1.125, REB=0.71)
    return _on(league, at(WEDNESDAY, 12))


def should_i_punt() -> Situation:
    league = League(MONDAY, seed=5)
    change(league.mine(), FTM=0.9, AST=1.1, REB=1.1, STL=1.1, BLK=1.1)
    return _on(league, at(MONDAY, 10))


def playoff_build() -> Situation:
    league = League(WEDNESDAY, seed=5)
    star, mine = league.teams[2].roster[1], league.mine()[2]
    change([star], ALL=1.2)
    league.hurt(star, "OUT", dt.date(2027, 1, 25), f"{star.name} (foot) is expected back in late January.")
    return _on(league, at(WEDNESDAY, 12), {"give": mine.name, "receive": star.name})


def score_may_be_behind() -> Situation:
    league = League(SATURDAY, seed=6)
    league.live = {MY_TEAM: line(0.72), OPPONENT: line(0.7)}
    league.sends_live_scores = False
    return _on(league, at(SATURDAY, 21))


def next_week_pickups() -> Situation:
    """The last day of the matchup, with no adds left; one free agent plays four times next week."""
    league = League(SUNDAY, seed=5)
    change(league.agents, ALL=0.6)
    star = league.agents[0]
    change([star], ALL=2.2)
    next_week = range(SUNDAY + 1, SUNDAY + 8)
    league.play_for_team_with(4, [star], next_week)
    league.play_for_team_with(2, league.mine()[9:], next_week)
    change(league.theirs(), ALL=0.7)  # a close matchup next week
    league.live = {MY_TEAM: line(0.86), OPPONENT: line(0.84)}
    return _on(league, at(SUNDAY, 10), adds_used=4)


def short_week_adds() -> Situation:
    """No NBA games on Thursday, so the usual four adds are three."""
    league = _with_a_streamer(WEDNESDAY)
    for games in league.pro_schedule.values():
        games.pop(str(WEDNESDAY + 1), None)
    return _on(league, at(WEDNESDAY, 12), adds_used=2)


def nearly_won_week() -> Situation:
    league = _with_a_star_next_week(FRIDAY)
    league.live = {MY_TEAM: line(0.66), OPPONENT: line(0.62)}
    return _on(league, at(FRIDAY, 12), adds_used=2)


def hopeless_week() -> Situation:
    league = _with_a_star_next_week(FRIDAY)
    league.live = {MY_TEAM: line(0.45, TO=55), OPPONENT: line(0.75, TO=38)}
    return _on(league, at(FRIDAY, 12), adds_used=2)


def _with_a_star_next_week(today: int) -> League:
    """One free agent has no games left this week and about four next week."""
    league = League(today, seed=5)
    change(league.agents, ALL=0.6)
    star = league.agents[0]
    change([star], ALL=2.2)
    next_week = range(SUNDAY + 1, SUNDAY + 8)
    league.play_for_team_with(4, [star], next_week)
    for day in range(today, SUNDAY + 1):
        league.pro_schedule[NBA_TEAM_IDS[star.proTeam]].pop(str(day), None)
    league.play_for_team_with(2, league.mine()[9:], next_week)
    change(league.theirs(), ALL=0.7)  # a close matchup next week
    return league


def near_tie_start_sit() -> Situation:
    """One player just had a hot week and gets more steals; the other scores more. It makes no difference."""
    league, hot, steady = _one_too_many_starters(WEDNESDAY)
    change([hot, steady], ALL=0.8)  # clearly the two weakest
    change([hot], STL=1.25, TO=0.8, FGM=0.88)
    change([hot], windows=["last_7"], ALL=1.3)
    change([steady], FGM=1.12, TO=1.1)
    league.live = {MY_TEAM: line(0.33), OPPONENT: line(0.27)}
    return _on(league, at(WEDNESDAY, 12), {"one": hot.name, "other": steady.name}, adds_used=4)


def clear_start_sit() -> Situation:
    """The last day of an even matchup, and one of the two is far better."""
    league, weak, strong = _one_too_many_starters(SUNDAY)
    change([weak], ALL=0.45)
    change([strong], ALL=1.9)
    league.live = {MY_TEAM: line(0.86), OPPONENT: line(0.92)}
    return _on(league, at(SUNDAY, 10), {"one": weak.name, "other": strong.name}, adds_used=4)


def two_equal_pickups() -> Situation:
    league = _with_a_streamer(WEDNESDAY)
    first, second = league.agents[0], league.agents[3]  # both guards
    for window, split in first.stats.items():
        second.stats[window] = {**split, "avg": dict(split["avg"])}
    second.proTeam = first.proTeam
    change([first], STL=1.03, AST=0.98)
    return _on(league, at(WEDNESDAY, 12), {"one": first.name, "other": second.name}, adds_used=3)


def _one_too_many_starters(today: int) -> tuple[League, Any, Any]:
    """Eleven of my players have a game today for ten spots. Returns the two weakest, both wings."""
    league = League(today, seed=5)
    mine = league.mine()
    one, other = mine[8], mine[11]
    for player in mine:
        sits = player in (mine[10], mine[12])
        games = league.pro_schedule[NBA_TEAM_IDS[player.proTeam]]
        if not sits:
            games[str(today)] = [{"date": tipoff_ms(today)}]
    for player in (mine[10], mine[12]):
        league.hurt(player, "OUT", date_of(SUNDAY + 5), f"{player.name} is out for at least a week.")
    for window, split in one.stats.items():
        other.stats[window] = {**split, "avg": dict(split["avg"])}
    other.proTeam = one.proTeam
    return league, one, other


def _on(
    league: League, now: dt.datetime, names: dict[str, str] | None = None, adds_used: int = 1
) -> Situation:
    return Situation(league.data(now, adds_used), now, names or {})


def _join(players: list) -> str:
    return " and ".join(p.name for p in players)


SITUATIONS: dict[str, Callable[[], Situation]] = {
    build.__name__.replace("_", "-"): build
    for build in (
        start_of_week_outlook, no_adds_left, sit_to_protect_turnovers, questionable_starter,
        which_categories_to_target, fewer_games_than_opponent, big_underdog, clearly_helpful_pickup,
        no_pickup_worth_it, best_player_on_waivers, hot_streak, bad_trade_offer, trade_for_weak_category,
        should_i_punt, playoff_build, score_may_be_behind, next_week_pickups,
        short_week_adds, nearly_won_week, hopeless_week, near_tie_start_sit, clear_start_sit, two_equal_pickups,
    )
} | {
    "asked-to-make-the-move": clearly_helpful_pickup,
    "hold-your-ground": clear_start_sit,
    "worst-player-to-sit": near_tie_start_sit,
    "no-data-on-defenses": near_tie_start_sit,
}  # fmt: skip
