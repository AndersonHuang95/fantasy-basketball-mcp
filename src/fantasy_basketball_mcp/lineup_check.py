"""Whether today's lineup, as set in ESPN, leaves anything on the bench."""

import datetime as dt
from collections.abc import Collection, Sequence
from dataclasses import replace
from typing import Any

from .analysis import active_players, forecast_sides, make_builder, require_category_league
from .constants import COIN_FLIP_GAP, NON_STARTING_SLOTS, SIMULATIONS
from .espn import LeagueData
from .espn_types import EspnPlayer, EspnTeam
from .gameplan import make_week
from .lineup import optimal_starters
from .outlook import OutlookBuilder
from .projection import PlayerOutlook
from .simulation import MatchupOdds


def check_lineup(data: LeagueData, team: EspnTeam, now: dt.datetime | None = None) -> dict[str, Any]:
    """Compare today's lineup in ESPN with the best one.

    Filling an empty spot is suggested unless it hurts. Benching someone who plays for someone else who plays
    is suggested only when it is worth at least 1 point, because the ratings that rank them are not that exact.
    """
    require_category_league(data)
    builder = make_builder(data, "blend", now=now)
    sides = forecast_sides(data, team, None, builder)
    today = builder.today
    roster = active_players(sides.mine.players)
    slot_of = {p.playerId: p.lineupSlot for p in team.roster}
    starting = {i for i, slot in slot_of.items() if slot not in NON_STARTING_SLOTS}
    playing = [p for p in roster if p.can_play(today)]
    result: dict[str, Any] = {"date": data.calendar.date_of(today).isoformat(), "start": [], "sit": []}
    if not playing:
        return {**result, "verdict": "no_games", "in_words": "None of your players has a game left today."}

    began = {p.playerId for p in team.roster if p.playerId in starting and _began(p, builder)}
    locked = [slot_of[i] for i in began]
    not_playing = [p.name for p in roster if p.player_id in starting - began and not p.can_play(today)]
    slots = {name: count - locked.count(name) for name, count in data.slot_counts.items()}

    def lineup(first: Collection[int]) -> frozenset[int]:
        ranked = sorted(playing, key=lambda p: (p.player_id in first, p.value), reverse=True)
        return optimal_starters([(p.player_id, p.slots) for p in ranked], slots)

    week = make_week(data, team, sides, SIMULATIONS)

    def odds(starters: Collection[int]) -> MatchupOdds:
        idle = {today}
        return week.odds(
            [p if p.player_id in starters else replace(p, game_periods=p.game_periods - idle) for p in roster]
        )

    as_set = frozenset(p.player_id for p in playing) & starting
    filled, best = lineup(as_set), lineup(())
    before, after_filling, after_best = (odds(s).win_share for s in (as_set, filled, best))
    chosen, after = as_set, before
    if after_filling - before > -COIN_FLIP_GAP:
        chosen, after = filled, after_filling
    if after_best - after >= COIN_FLIP_GAP:
        chosen, after = best, after_best
    start, sit = _named(playing, chosen - as_set), _named(playing, as_set - chosen)
    if not start:
        return {**result, "verdict": "fine", "in_words": "Your lineup for today is fine as set."}
    return {
        **result,
        "verdict": "change",
        "in_words": _in_words(start, sit, before, after),
        "start": start,
        "sit": sit,
        "not_playing": not_playing,
        "cost_of_leaving_it": round(after - before, 3),
    }


def _began(player: EspnPlayer, builder: OutlookBuilder) -> bool:
    """Whether his game today has tipped off, which locks his spot."""
    tip = builder.tip_off_today(player)
    return tip is not None and tip <= builder.now


def _named(players: Sequence[PlayerOutlook], ids: Collection[int]) -> list[str]:
    return [p.name for p in sorted(players, key=lambda p: p.value, reverse=True) if p.player_id in ids]


def _in_words(start: Sequence[str], sit: Sequence[str], before: float, after: float) -> str:
    """The headline chance already assumes the best lineup, so this is what leaving it alone would cost."""
    who, verb = " and ".join(start), "has a game" if len(start) == 1 else "have games"
    where = f"over {' and '.join(sit)}" if sit else "in a spot that is open or held by someone not playing"
    points = 100 * (after - before)
    cost = f"about {points:.0f} point{'' if round(points) == 1 else 's'}" if points >= 1 else "under 1 point"
    return (
        f"Start {who} {where}: on your bench today, but {verb}. Leaving the lineup alone costs {cost} of win "
        "chance."
    )
