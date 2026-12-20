"""The league each eval in evals.toml takes place in. ``tests/test_evals.py`` checks they match their ``setup``."""

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field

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
)
from fantasy_basketball_mcp.espn import LeagueData
from fantasy_basketball_mcp.waivers import Waiver

WEEK = range(MONDAY, SUNDAY + 1)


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
    )
} | {"asked-to-make-the-move": clearly_helpful_pickup}  # fmt: skip
