"""Which player to start when there is one spot, and whether the choice matters at all."""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal

from .analysis import MatchupSides, active_players, forecast_sides, make_builder, require_category_league
from .constants import COIN_FLIP_GAP, MEANINGFUL_WIN_PROB_DELTA, SIMULATIONS
from .espn import LeagueData
from .espn_types import EspnTeam
from .gameplan import make_week
from .lineup import optimal_starters
from .plain import in_words
from .projection import PlayerOutlook
from .season import ScoringPeriod
from .simulation import MatchupOdds

Verdict = Literal["coin_flip", "lean", "clear", "start_all", "no_choice"]
CATEGORY_GAP_SHOWN = 0.02
BASIS = (
    "Each option starts that player and sits the others named, on this date only; every other day uses the best "
    f"lineup. Ties count as half. Under {COIN_FLIP_GAP * 100:.0f} point is a coin flip and under "
    f"{MEANINGFUL_WIN_PROB_DELTA * 100:.0f} is a lean. Single start/sit choices were not tested on past seasons."
)


def compare_starters(
    data: LeagueData,
    team: EspnTeam,
    names: Sequence[str],
    date: str | None,
    return_dates: Mapping[str, str] | None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    builder = make_builder(data, "blend", return_dates, now=now)
    sides = forecast_sides(data, team, None, builder)
    day = _day(data, sides, date)
    roster = active_players(sides.mine.players)
    options = _named(team, roster, names)
    result = {
        "as_of": sides.as_of,
        "matchup_period": sides.matchup_period,
        "date": data.calendar.date_of(day).isoformat(),
    }
    idle = [p.name for p in options if not p.can_play(day)]
    if len(options) - len(idle) < 2:
        playing = [p.name for p in options if p.name not in idle]
        start = f"Start {playing[0]}. " if playing else ""
        words = f"{start}Not available that day, or already tipped off: {', '.join(idle)}."
        return {**result, "verdict": "no_choice", "in_words": words, "options": []}
    options = [p for p in options if p.name not in idle]
    best = _starters(roster, day, data.slot_counts)
    benched = [p.name for p in roster if p.can_play(day) and p.player_id not in best]
    all_fit = {p.player_id for p in options} <= best
    if all_fit and not benched:
        words = (
            "Everyone with a game that day fits in the lineup, so there is no need to choose. To see what benching "
            "someone anyway would do, use evaluate_sitting."
        )
        return {**result, "verdict": "start_all", "in_words": words, "options": []}

    week = make_week(data, team, sides, SIMULATIONS)
    odds = {p.name: week.odds(_with_starter(roster, p, options, day, data.slot_counts)) for p in options}
    ranked = sorted(odds, key=lambda name: odds[name].win_share, reverse=True)
    gap = odds[ranked[0]].win_share - odds[ranked[1]].win_share
    verdict = _verdict(gap)
    return {
        **result,
        "verdict": verdict,
        "gap": round(gap, 3),
        "in_words": _in_words(verdict, ranked, gap),
        "options": [{"start": name, "win_chance": round(odds[name].win_share, 3)} for name in ranked],
        "category_odds": _category_odds(odds, ranked, data.categories),
        **({"not_playing": idle} if idle else {}),
        **({"best_lineup": _best_lineup(len(options), benched)} if all_fit else {}),
        "assumptions": {n: note for n, note in sides.mine.report["assumptions"].items() if n in odds},
        "basis": BASIS,
    }


def evaluate_sitting(
    data: LeagueData,
    team: EspnTeam,
    names: Sequence[str] | None,
    date: str | None,
    return_dates: Mapping[str, str] | None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """What benching a starter and leaving the spot empty does, e.g. to protect a lead in turnovers."""
    require_category_league(data)
    sides = forecast_sides(data, team, None, make_builder(data, "blend", return_dates, now=now))
    day = _day(data, sides, date)
    roster = active_players(sides.mine.players)
    best = _starters(roster, day, data.slot_counts)
    asked = _named(team, roster, names, least=1) if names else [p for p in roster if p.player_id in best]
    starting = [p for p in asked if p.player_id in best]
    result = {
        "as_of": sides.as_of,
        "matchup_period": sides.matchup_period,
        "date": data.calendar.date_of(day).isoformat(),
    }
    if not starting:
        who = ", ".join(p.name for p in asked) or "Nobody"
        words = f"Nothing to decide: {who} would not start that day anyway."
        return {**result, "verdict": "no_choice", "in_words": words, "options": []}

    week = make_week(data, team, sides, SIMULATIONS)

    def odds(sitting: Sequence[PlayerOutlook]) -> MatchupOdds:
        playing = best - {p.player_id for p in sitting}
        return week.odds([p if p.player_id in playing else _off(p, day) for p in roster])

    before = odds(())
    groups = [[p] for p in starting] + ([starting] if len(starting) > 1 else [])
    outcomes = sorted(((g, odds(g)) for g in groups), key=lambda o: o[1].win_share, reverse=True)
    change = outcomes[0][1].win_share - before.win_share
    who = " and ".join(p.name for p in outcomes[0][0])
    helps = change >= COIN_FLIP_GAP
    return {
        **result,
        "verdict": "sit" if helps else "play_everyone",
        "in_words": (
            f"Sitting {who} raises your win chance by {100 * change:.1f} points."
            if helps
            else "Play everyone: sitting anyone checked gains less than 1 point, or lowers your win chance."
        ),
        "win_chance_playing_everyone": round(before.win_share, 3),
        "options": [
            {
                "sit": [p.name for p in group],
                "change": round(after.win_share - before.win_share, 3),
                "category_odds": in_words(before, after, data.categories)["category_odds"],
            }
            for group, after in outcomes
        ],
        "basis": "Each option leaves the spot empty on this date only. Ties count as half.",
    }


def _best_lineup(options: int, benched: Sequence[str]) -> str:
    everyone = "both" if options == 2 else "all"
    return f"The best lineup by overall value starts {everyone} and sits {', '.join(benched)}."


def _off(player: PlayerOutlook, day: ScoringPeriod) -> PlayerOutlook:
    return replace(player, game_periods=player.game_periods - {day})


def _day(data: LeagueData, sides: MatchupSides, date: str | None) -> ScoringPeriod:
    if date is None:
        return sides.periods[0]
    try:
        day = data.calendar.period_of(dt.date.fromisoformat(date))
    except ValueError as exc:
        raise ValueError(f"date: {date!r} is not a YYYY-MM-DD date.") from exc
    if day not in sides.periods:
        first, last = (data.calendar.date_of(sides.periods[i]) for i in (0, -1))
        raise ValueError(f"date must be in the current matchup, between {first} and {last}.")
    return day


def _named(
    team: EspnTeam, roster: Sequence[PlayerOutlook], names: Sequence[str], least: int = 2
) -> list[PlayerOutlook]:
    by_name = {p.name.casefold(): p for p in roster}
    keys = list(dict.fromkeys(n.strip().casefold() for n in names))
    unknown = [n for n in names if n.strip().casefold() not in by_name]
    if unknown:
        raise ValueError(
            f"Not on {team.team_name}, or on injured reserve: {', '.join(unknown)}. Use full names."
        )
    if len(keys) < least:
        raise ValueError("Name at least two different players.")
    return [by_name[k] for k in keys]


def _starters(
    players: Sequence[PlayerOutlook],
    day: ScoringPeriod,
    slots: Mapping[str, int],
    first: PlayerOutlook | None = None,
) -> frozenset[int]:
    """Who starts that day in the best lineup, or the best one that includes ``first``."""
    ranked = sorted(players, key=lambda p: (p is first, p.value), reverse=True)
    return optimal_starters([(p.player_id, p.slots) for p in ranked if p.can_play(day)], slots)


def _with_starter(
    roster: Sequence[PlayerOutlook],
    chosen: PlayerOutlook,
    options: Sequence[PlayerOutlook],
    day: ScoringPeriod,
    slots: Mapping[str, int],
) -> list[PlayerOutlook]:
    """The roster with ``chosen`` starting that day and the other options sitting."""
    allowed = [p for p in roster if p is chosen or p not in options]
    starters = _starters(allowed, day, slots, chosen)
    return [p if p.player_id in starters else _off(p, day) for p in roster]


def _verdict(gap: float) -> Verdict:
    if gap < COIN_FLIP_GAP:
        return "coin_flip"
    return "lean" if gap < MEANINGFUL_WIN_PROB_DELTA else "clear"


def _in_words(verdict: Verdict, ranked: Sequence[str], gap: float) -> str:
    best, second = ranked[:2]
    points = f"{100 * gap:.1f} points"
    return {
        "coin_flip": f"Coin flip: start either {best} or {second}. The win chance differs by only {points}.",
        "lean": f"Slight lean to {best} over {second}: {points} of win chance. Close enough to go either way.",
        "clear": f"Start {best}: {points} of win chance better than {second}.",
    }[verdict]


def _category_odds(
    odds: Mapping[str, MatchupOdds], ranked: Sequence[str], categories: Sequence[str]
) -> dict[str, dict[str, str]]:
    """Each option's chance in the categories where the options differ."""
    shares = {
        c: {name: odds[name].category_win[c] + odds[name].category_tie[c] / 2 for name in ranked}
        for c in categories
    }
    return {
        c: {name: f"{share:.0%}" for name, share in by_name.items()}
        for c, by_name in shares.items()
        if max(by_name.values()) - min(by_name.values()) >= CATEGORY_GAP_SHOWN
    }
