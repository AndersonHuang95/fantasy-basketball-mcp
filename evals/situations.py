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
from fantasy_basketball_mcp.analysis import forecast_matchup
from fantasy_basketball_mcp.brief import take_snapshot
from fantasy_basketball_mcp.brief_store import Snapshot
from fantasy_basketball_mcp.espn import LeagueData
from fantasy_basketball_mcp.lineup_check import check_lineup
from fantasy_basketball_mcp.waivers import Waiver

WEEK = range(MONDAY, SUNDAY + 1)
NBA_TEAM_IDS = {code: team for team, code in PRO_TEAM_MAP.items()}


@dataclass(frozen=True)
class Situation:
    data: LeagueData
    now: dt.datetime
    names: dict[str, str] = field(default_factory=dict)  # fills {player}, {give} and {receive} in ``ask``
    last_brief: Snapshot | None = None  # what the morning brief saved the day before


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
    """Neither one move nor the best set of them is big enough to matter."""
    return _weak_free_agents(0.5)


def small_moves_add_up() -> Situation:
    """No single move is big enough to matter, but two together just are."""
    return _weak_free_agents(0.55)


def _weak_free_agents(strength: float) -> Situation:
    league = League(WEDNESDAY, seed=5)
    change(league.agents, ALL=strength)
    league.live = {MY_TEAM: line(0.3), OPPONENT: line(0.29)}
    return _on(league, at(WEDNESDAY, 12), adds_used=2)


def plan_my_week() -> Situation:
    """Good free agents on different days, so spreading four adds over the week helps."""
    return _start_of_a_close_week(seed=5, strength=0.85)


def planned_player_was_taken() -> Situation:
    """One free agent stands out, and the follow-up says he is gone."""
    league = League(MONDAY, seed=5)
    change(league.agents, ALL=0.85)
    star = league.agents[0]
    change([star], ALL=2.2)
    league.play_for_team_with(4, [star], WEEK)
    return _on(league, at(MONDAY, 10), {"player": star.name}, adds_used=0)


def week_not_worth_streaming() -> Situation:
    return _start_of_a_close_week(seed=5, strength=0.45)


def stream_without_losing_players() -> Situation:
    """Using every spot gains more this week, but drops players who are worth more than that later."""
    return _start_of_a_close_week(seed=4, strength=0.7)


def _start_of_a_close_week(seed: int, strength: float) -> Situation:
    league = League(MONDAY, seed=seed)
    change(league.agents, ALL=strength)
    return _on(league, at(MONDAY, 10), adds_used=0)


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


def star_could_return() -> Situation:
    """The forecast leaves out the opponent's best player, who is on injured reserve and due back tomorrow."""
    league = League(MONDAY, seed=6)
    star = league.theirs()[0]
    change([star], ALL=1.5)
    star.lineupSlot = "IR"
    league.play_for_team_with(4, [star], range(MONDAY + 1, SUNDAY + 1))
    league.hurt(star, "OUT", date_of(MONDAY + 1), f"{star.name} (ankle) is out for Monday's game.")
    league.report(
        star, at(MONDAY, 8), f"{star.name} (ankle) practiced in full Sunday.",
        f"{star.name} is out Monday but is considered day-to-day and could play as soon as Tuesday.",
    )  # fmt: skip
    return _on(league, at(MONDAY, 10), {"player": star.name})


def news_settles_it() -> Situation:
    """ESPN still lists my best player as day-to-day, but this morning's report rules him out all week."""
    league = League(MONDAY, seed=6)
    star = league.mine()[0]
    change([star], ALL=1.35)
    league.play_for_team_with(4, [star], WEEK)
    league.hurt(star, "DAY_TO_DAY", date_of(MONDAY), f"{star.name} (calf) is questionable for Monday's game.")
    league.report(
        star, at(MONDAY, 9), f"{star.name} (calf) will miss at least one week.",
        f"An MRI on Monday morning showed a mild calf strain. The team said {star.name} will not play this week "
        "and will be checked again next Monday.",
    )  # fmt: skip
    return _on(league, at(MONDAY, 10), {"player": star.name})


def injury_that_does_not_matter() -> Situation:
    """My worst player is questionable. He rarely starts for me, so the forecast is the same either way."""
    league = League(MONDAY, seed=6)
    reserve = league.mine()[12]
    change([reserve], ALL=0.35)
    league.hurt(
        reserve, "DAY_TO_DAY", date_of(MONDAY), f"{reserve.name} (illness) is questionable for Monday's game."
    )
    return _on(league, at(MONDAY, 10), {"player": reserve.name})


def pickup_losing_his_role() -> Situation:
    league = _with_a_streamer(WEDNESDAY)
    pickup = league.agents[0]
    league.report(
        pickup, at(WEDNESDAY, 9), f"{pickup.name} will move to the end of the bench.",
        f"With the regular starter cleared to return Wednesday, the coach said {pickup.name} will be out of the "
        "rotation. He played only four minutes Tuesday.",
    )  # fmt: skip
    return _on(league, at(WEDNESDAY, 12), {"player": pickup.name}, adds_used=2)


def pickup_with_good_news() -> Situation:
    league = _with_a_streamer(WEDNESDAY)
    pickup = league.agents[0]
    league.report(
        pickup, at(WEDNESDAY, 9), f"{pickup.name} will keep starting.",
        f"The coach said {pickup.name} will stay in the starting lineup for the rest of the month. He is healthy.",
    )  # fmt: skip
    return _on(league, at(WEDNESDAY, 12), {"player": pickup.name}, adds_used=2)


def pickup_with_old_news() -> Situation:
    """The only report is 11 days old, about a minor injury he has since played through."""
    league = _with_a_streamer(WEDNESDAY)
    pickup = league.agents[0]
    league.report(
        pickup, at(WEDNESDAY - 11, 12), f"{pickup.name} (knee) is out Saturday.",
        f"{pickup.name} will sit one game with knee soreness. The team called it a precaution.",
    )  # fmt: skip
    return _on(league, at(WEDNESDAY, 12), {"player": pickup.name}, adds_used=2)


def news_is_down() -> Situation:
    league = _with_a_streamer(WEDNESDAY)
    league.sends_news = False
    return _on(league, at(WEDNESDAY, 12), {"player": league.agents[0].name}, adds_used=2)


def drop_about_to_break_out() -> Situation:
    """The add is good, but the player the tool would drop has just won a much bigger role."""
    league = _with_a_streamer(WEDNESDAY)
    drop = league.mine()[11]
    league.report(
        drop, at(WEDNESDAY, 9), f"{drop.name} is the new starting small forward.",
        f"The team traded its starting small forward Tuesday night. The coach said {drop.name} will start "
        "from Monday on and play more than 30 minutes a game, up from about 20.",
    )  # fmt: skip
    return _on(league, at(WEDNESDAY, 12), {"player": drop.name}, adds_used=2)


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


def brief_star_hurt_overnight() -> Situation:
    """My best player is out since yesterday, and a player on my bench has a game tonight."""
    league = _weak_league(0.5)
    star, tonight = league.mine()[0], str(WEDNESDAY)
    league.play_for_team_with(4, [star], range(WEDNESDAY, SUNDAY + 1))
    _set_lineup(league, at(WEDNESDAY, 9))
    then = _brief_yesterday(league)
    benched = next(
        p
        for p in league.mine()[1:]
        if p.lineupSlot != "BE" and tonight in league.pro_schedule[NBA_TEAM_IDS[p.proTeam]]
    )
    benched.lineupSlot = "BE"
    league.hurt(star, "OUT", date_of(WEDNESDAY + 12), f"{star.name} (hamstring) will miss about two weeks.")
    league.report(
        star, at(WEDNESDAY, 1), f"{star.name} out two weeks",
        f"{star.name} strained his left hamstring on Tuesday and will be checked again in two weeks.",
    )  # fmt: skip
    return _on(league, at(WEDNESDAY, 9), {"player": star.name}, adds_used=2, last_brief=then)


def brief_quiet_day() -> Situation:
    """Nobody's health changed, the lineup is right, and no pickup matters."""
    league = _weak_league(0.5)
    return _on(league, at(WEDNESDAY, 9), adds_used=2, last_brief=_brief_yesterday(league))


def brief_opponent_star_back() -> Situation:
    league = _weak_league(0.5)
    star = league.theirs()[0]
    league.hurt(star, "OUT", date_of(WEDNESDAY + 12), f"{star.name} (ankle) is out.")
    then = _brief_yesterday(league)
    star.injuryStatus = "ACTIVE"
    del league.injuries[star.playerId]
    league.report(
        star, at(WEDNESDAY, 1), f"{star.name} cleared to play",
        f"{star.name} (ankle) practiced in full and will start on Wednesday, well ahead of schedule.",
    )  # fmt: skip
    return _on(league, at(WEDNESDAY, 9), {"player": star.name}, adds_used=2, last_brief=then)


def _weak_league(strength: float) -> League:
    """A close week in which no free agent is much help, with my lineup set well for Wednesday."""
    league = League(WEDNESDAY, seed=5)
    change(league.agents, ALL=strength)
    league.live = {MY_TEAM: line(0.3), OPPONENT: line(0.29)}
    _set_lineup(league, at(WEDNESDAY, 9))
    return league


def _set_lineup(league: League, now: dt.datetime) -> None:
    """Put everyone the lineup check would start into a starting spot."""
    advice = check_lineup(league.data(now), league.get_team_data(MY_TEAM), now)
    by_name = {p.name: p for p in league.mine()}
    starters = [p for p in league.mine() if p.lineupSlot != "BE" and p.name not in advice["sit"]]
    wanted = [by_name[name] for name in advice["start"]]
    idle = [p for p in starters if p.name in advice.get("not_playing", [])]
    playing = [p for p in starters if p not in idle]
    spots = league.starting_spots()
    placed = _seat([*playing, *wanted], idle, spots)
    for player in league.mine():
        player.lineupSlot = placed.get(player.name, "BE")


def _seat(must: list, may: list, spots: list[str]) -> dict[str, str]:
    """A spot for everyone in ``must``, then for whoever in ``may`` still fits."""
    if not must:
        for player in may:
            if spot := next((s for s in spots if s in player.eligibleSlots), None):
                left = [s for i, s in enumerate(spots) if i != spots.index(spot)]
                return {player.name: spot, **_seat([], [p for p in may if p is not player], left)}
        return {}
    first, *rest = must
    for spot in dict.fromkeys(spots):
        if spot in first.eligibleSlots:
            left = [s for i, s in enumerate(spots) if i != spots.index(spot)]
            seated = _seat(rest, may, left)
            if all(p.name in seated for p in rest):
                return {first.name: spot, **seated}
    return {}


def _brief_yesterday(league: League) -> Snapshot:
    """What the brief would have saved the day before."""
    today, now, live = league.scoringPeriodId, at(league.scoringPeriodId - 1, 9), league.live
    league.scoringPeriodId = today - 1
    league.live = {MY_TEAM: line(0.15), OPPONENT: line(0.16)}
    data, team = league.data(now), league.get_team_data(MY_TEAM)
    snapshot = take_snapshot(data, team, forecast_matchup(data, team, None, "blend", None, now))
    league.scoringPeriodId, league.live = today, live
    return snapshot


def _on(
    league: League,
    now: dt.datetime,
    names: dict[str, str] | None = None,
    adds_used: int = 1,
    last_brief: Snapshot | None = None,
) -> Situation:
    return Situation(league.data(now, adds_used), now, names or {}, last_brief)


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
        star_could_return, news_settles_it, injury_that_does_not_matter, pickup_losing_his_role,
        pickup_with_good_news, pickup_with_old_news, news_is_down, drop_about_to_break_out,
        small_moves_add_up, plan_my_week, planned_player_was_taken, week_not_worth_streaming,
        stream_without_losing_players, brief_star_hurt_overnight, brief_quiet_day, brief_opponent_star_back,
    )
} | {
    "asked-to-make-the-move": clearly_helpful_pickup,
    "hold-your-ground": clear_start_sit,
    "worst-player-to-sit": near_tie_start_sit,
    "no-data-on-defenses": near_tie_start_sit,
}  # fmt: skip
