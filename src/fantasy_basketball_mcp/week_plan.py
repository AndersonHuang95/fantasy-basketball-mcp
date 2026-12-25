"""A dated schedule of pickups for one matchup: who to add on which day, and who makes room."""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .analysis import (
    MatchupSides,
    active_players,
    forecast_sides,
    make_builder,
    may_punt,
    notes_by_name,
    require_category_league,
    scores_each_category,
)
from .constants import COIN_FLIP_GAP, PICKUP_GAIN_KEPT, WORTHWHILE_PICKUP_GAIN, WORTHWHILE_SCHEDULE_GAIN
from .espn import LeagueData
from .espn_types import EspnTeam
from .gameplan import MAX_PLANNED_ADDS, make_week
from .pickups import POOL_SIZE, SeasonCost, ids_to_avoid, ids_to_keep, no_adds_left, timing
from .plain import RATING_SCALE, in_words
from .projection import PlayerOutlook
from .ranking import shortlist
from .schedule import Forecast, Move, Schedule, Way, add_moves, backup_for, moves_of, start_schedule
from .season import MatchupPeriod, ScoringPeriod
from .simulation import MatchupOdds
from .strategy import describe
from .waivers import WAIVERS_UNKNOWN

WAYS: tuple[Way, ...] = ("any_day", "one_spot")


@dataclass(frozen=True)
class _Planner:
    """Everything needed to turn a schedule into dates and names."""

    data: LeagueData
    sides: MatchupSides
    now: dt.datetime
    first_day: ScoringPeriod  # the first day a new add can play
    candidates: tuple[PlayerOutlook, ...]
    forecast: Forecast
    season: SeasonCost

    def describe(self, schedule: Schedule, simulated_gain: float, worth_making: bool) -> dict[str, Any]:
        moves = moves_of(schedule, self.forecast.end, self.first_day)
        used = [spot for spot in schedule if len(spot) > 1]
        lost = [spot[0].player for spot in used if spot[0].player]
        last = [spot[-1].player for spot in used if spot[-1].player]
        before = self.forecast.odds(tuple(spot[:1] for spot in schedule))
        gain = simulated_gain * PICKUP_GAIN_KEPT
        later = self.season.swap(last, lost)
        return {
            "worth_making": worth_making,
            "realistic_gain": round(gain, 3),
            "win_chance_now": round(before.win_share, 3),
            "win_chance_after": round(before.win_share + gain, 3),
            "moves": self._moves(moves, schedule),
            "players_lost": [p.name for p in lost],
            "if_never_undone": later,
            "later_weeks_lose_more": later is not None and -later > gain,
            "in_words": self._in_words(before, self.forecast.odds(schedule), gain),
        }

    def _in_words(self, before: MatchupOdds, after: MatchupOdds, gain: float) -> dict[str, Any]:
        """Better and worse categories apart, because a lower chance in turnovers reads like good news."""
        words = in_words(before, after, self.data.categories, gain=gain, matchup="this matchup")
        odds = words.pop("category_odds")
        better = {c for c in odds if _share(after, c) > _share(before, c)}
        return {
            **words,
            "better_odds_in": {c: change for c, change in odds.items() if c in better},
            "worse_odds_in": {c: change for c, change in odds.items() if c not in better},
        }

    def _moves(self, moves: Sequence[Move], schedule: Schedule) -> list[dict[str, Any]]:
        """Each move with its own backup, so two failed pickups do not lead to the same player."""
        described = []
        left = self.candidates
        for move in moves:
            backup = backup_for(move, schedule, left, self.forecast)
            left = tuple(c for c in left if c is not backup)
            described.append(self._move(move, backup))
        return described

    def _move(self, move: Move, backup: PlayerOutlook | None) -> dict[str, Any]:
        deadline = self.data.first_tip(move.day)
        today = self.data.league.scoringPeriodId
        return {
            "add": move.add.name,
            "drop": move.drop.name if move.drop else None,
            "make_from": self._day(move.free_from),
            "make_before": f"{deadline:%a %b} {deadline.day}, {deadline:%I:%M %p} ET" if deadline else None,
            "can_do_today": move.free_from <= today,
            "games_for_you": [
                self._day(d)
                for d in self.sides.periods
                if move.day <= d < move.until and move.add.can_play(d)
            ],
            "backup": backup.name if backup else None,
        }

    def _day(self, period: ScoringPeriod) -> str:
        date = self.data.calendar.date_of(period)
        return f"{date:%a} {date.isoformat()}"


def plan_week(
    data: LeagueData,
    team: EspnTeam,
    keep: Sequence[str] = (),
    avoid: Sequence[str] = (),
    return_dates: Mapping[str, str] | None = None,
    matchup_period: MatchupPeriod | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    pool = {p.playerId: p for p in data.league.free_agents(size=POOL_SIZE)}
    avoided = ids_to_avoid(data, pool, avoid)
    protected = ids_to_keep(team, keep)
    builder = make_builder(data, "blend", return_dates, tuple(pool.values()), now)
    sides = forecast_sides(data, team, matchup_period, builder)
    moves = data.move_summary(team.team_id, sides.matchup_period)
    left = moves["left_this_matchup"] if moves else None
    adds = MAX_PLANNED_ADDS if left is None else min(left, MAX_PLANNED_ADDS)
    worthless = builder.baseline.total(dict.fromkeys((*data.categories, "FGM", "FGA", "FTM", "FTA"), 0.0))
    roster = tuple(
        p if p.plays_again else replace(p, value=worthless) for p in active_players(sides.mine.players)
    )
    week = make_week(data, team, sides)
    odds = week.odds(roster)
    situation = describe(
        odds,
        data.categories,
        may_punt=may_punt(data, sides.matchup_period),
        each_category=scores_each_category(data),
    )
    first_day = _first_day(data, sides, builder.now)
    result = {
        "as_of": sides.as_of,
        "matchup_period": sides.matchup_period,
        "days_remaining": len(sides.periods),
        "win_probability_now": round(odds.win_share, 3),
        "moves": moves,
        **({"avoided": list(avoided.values())} if avoided else {}),
        **timing(data, team, sides, builder.now, builder.today),
    }
    can_drop = len(roster) < data.roster_spots or any(p.player_id not in protected for p in roster)
    if reason := _why_not(moves, situation, can_drop, first_day):
        return {**result, "recommended": None, "advice": reason, "schedules": {}}

    assert first_day is not None  # noqa: S101 - _why_not covers it
    waivers = data.waivers or {}
    available, notes = builder.build_all(p for i, p in pool.items() if i not in avoided and i not in waivers)
    days = [d for d in sides.periods if d >= first_day]
    candidates = shortlist(available, days, worthless)
    forecast = Forecast(week)
    planner = _Planner(
        data, sides, builder.now, first_day, candidates, forecast, SeasonCost(data, team, builder)
    )
    begin = start_schedule(roster, sides.periods[0], data.roster_spots)
    schedules = {}
    for way in WAYS:
        schedule, gain = add_moves(begin, candidates, forecast, way, first_day, adds, protected)
        if gain > 0:
            worth_making = gain >= WORTHWHILE_PICKUP_GAIN
            if way == "any_day" and worth_making and gain < WORTHWHILE_SCHEDULE_GAIN:
                # Too small to trust by itself, unless suggest_pickups would call the same week's plan worth making.
                _, at_once = add_moves(begin, candidates, forecast, "day_one", first_day, adds, protected)
                worth_making = at_once >= WORTHWHILE_PICKUP_GAIN
            schedules[way] = planner.describe(schedule, gain, worth_making)
    must_win = not may_punt(data, sides.matchup_period)
    recommended = _recommend(schedules, must_win)
    named = {p.name for p in roster} | set(planned_players({"schedules": schedules}))
    assumptions = notes_by_name(notes) | sides.mine.report["assumptions"]
    return {
        **result,
        "recommended": recommended,
        "advice": _advice(recommended, schedules, must_win),
        "schedules": schedules,
        "basis": _basis(data, sides),
        "assumptions": {name: note for name, note in assumptions.items() if name in named},
        "unsupported_categories": list(data.unsupported_categories),
    }


def _share(odds: MatchupOdds, category: str) -> float:
    return odds.category_win[category] + odds.category_tie[category] / 2


def _first_day(data: LeagueData, sides: MatchupSides, now: dt.datetime) -> ScoringPeriod | None:
    """The first day left on which a new add can play, or None.

    Once a day's games start, ESPN puts a new add on the roster the next day.
    """
    for day in sides.periods:
        tip = data.first_tip(day)
        if tip is None or now < tip:
            return day
    return None


def _why_not(
    moves: Mapping[str, Any] | None,
    situation: Mapping[str, Any],
    can_drop: bool,
    first_day: ScoringPeriod | None,
) -> str | None:
    """Why there is nothing to schedule, if so."""
    if none_left := no_adds_left(moves):
        return none_left.replace(", so the players below are for reference only", "").replace(
            " The players below are for reference only.", ""
        )
    if first_day is None:
        return "Too late for this matchup: its last games have started, so an add now counts toward the next one."
    if not can_drop:
        return "Nobody can be dropped: every player is on the keep list."
    if situation["recommendation"] != "push":
        return (
            f"{situation['why']} Schedules were only tested on close weeks, so none is given here. Call "
            "suggest_pickups, whose strategy covers a week like this one."
        )
    return None


def _recommend(schedules: Mapping[Way, Mapping[str, Any]], must_win: bool) -> Way | None:
    """The best schedule worth making.

    One spot wins a near tie, because it gives up fewer players. It also wins if any_day would cost a typical later
    week more than it gains now, unless a loss ends the season. That is a judgment call: the backtest scored only
    the week itself, so a later cost is a reason to warn, not to hold.
    """
    worth = {way: s for way, s in schedules.items() if s["worth_making"]}
    if len(worth) < len(WAYS):
        return next(iter(worth), None)
    full, single = (worth[way] for way in WAYS)
    tie = full["realistic_gain"] - single["realistic_gain"] < COIN_FLIP_GAP
    guts_team = full["later_weeks_lose_more"] and not single["later_weeks_lose_more"] and not must_win
    return "one_spot" if tie or guts_team else "any_day"


def _advice(recommended: Way | None, schedules: Mapping[Way, Mapping[str, Any]], must_win: bool) -> str:
    full = schedules.get("any_day")
    too_costly = ""
    if full and full["worth_making"] and full["later_weeks_lose_more"] and not must_win:
        cost = (
            f"drops players who are worth {_points(-full['if_never_undone'])} in every later week if you cannot get "
            "them back"
        )
        too_costly = (
            f" The catch: it {cost}. So it makes sense mainly if this week matters more to you."
            if recommended == "any_day"
            else f" any_day would gain {_points(full['realistic_gain'])} this week, but {cost}."
        )
    if recommended is None:
        if not schedules:
            return "Hold: no available player improves this week's chances."
        return "Hold: every gain is too small to tell from luck."
    chosen = schedules[recommended]
    today = [m["add"] for m in chosen["moves"] if m["can_do_today"]]
    now = f"Make today: add {', '.join(today)}. " if today else "Nothing to do today. "
    other = schedules.get("one_spot") if recommended == "any_day" else None
    cheaper = (
        f" one_spot gains {_points(other['realistic_gain'])} instead of "
        f"{_points(chosen['realistic_gain'])}, but gives up {len(other['players_lost'])} player(s) instead of "
        f"{len(chosen['players_lost'])}."
        if other and other["worth_making"] and len(other["players_lost"]) < len(chosen["players_lost"])
        else ""
    )
    tie = (
        f" any_day gains {_points(full['realistic_gain'])} instead of {_points(chosen['realistic_gain'])}, too close "
        f"to matter, and gives up {len(full['players_lost'])} players instead of {len(chosen['players_lost'])}."
        if recommended == "one_spot"
        and full
        and full["worth_making"]
        and not too_costly
        and len(full["players_lost"]) > len(chosen["players_lost"])
        else ""
    )
    return (
        f"Follow schedules.{recommended}. {now}Later moves are provisional: other teams can take a player first, "
        f"so ask again before each one.{cheaper}{tie}{too_costly}"
    )


def _points(chance: float) -> str:
    points = round(100 * chance)
    return f"{points} point{'' if points == 1 else 's'}"


def _basis(data: LeagueData, sides: MatchupSides) -> str:
    partial = len(sides.periods) < len(sides.all_periods)
    return (
        "realistic_gain is the change in this matchup's win chance after every move in the schedule, cut to "
        f"{PICKUP_GAIN_KEPT:.0%} of the simulated gain. In past close weeks, spreading pickups over any day and "
        "spot won more than making them all on day one, but about one planned pickup a week went to another team "
        "first. if_never_undone is the change in a typical later matchup. Players on waivers are left out, because "
        "claims can fail. "
        + (
            "Only schedules made at the start of a week were tested, so this one is less certain. "
            if partial
            else ""
        )
        + RATING_SCALE
        + ("" if data.waivers is not None else f" {WAIVERS_UNKNOWN}")
    )


def planned_players(result: Mapping[str, Any]) -> list[str]:
    """Everyone a plan names, the recommended schedule first and backups last."""
    chosen = result.get("recommended")
    schedules = sorted(result["schedules"].items(), key=lambda item: item[0] != chosen)
    moves = [m for _, schedule in schedules for m in schedule["moves"]]
    names = [*(m[k] for m in moves for k in ("add", "drop")), *(m["backup"] for m in moves)]
    return list(dict.fromkeys(name for name in names if name))
