"""Who to add this week, who to drop for them, and what that costs later."""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from .analysis import (
    MatchupSides,
    active_players,
    forecast_sides,
    make_builder,
    notes_by_name,
    require_category_league,
)
from .constants import COIN_FLIP_GAP, PICKUP_GAIN_KEPT, PICKUP_SIMULATIONS, Position
from .espn import LeagueData
from .espn_types import EspnPlayer, EspnTeam
from .gameplan import Choices, game_plan, make_week
from .outlook import OutlookBuilder
from .plain import RATING_SCALE, in_words
from .projection import PlayerOutlook
from .ranking import Pickup, rank_pickups, shortlist
from .roles import describe_role
from .season import MatchupPeriod, ScoringPeriod
from .simulation import MatchupOdds
from .trade import RosterRules, SeasonModel, fit_roster
from .trade_tools import season_frames
from .waivers import WAIVERS_UNKNOWN

POOL_SIZE = 150  # most-owned available players
CATEGORY_CHANGE_SHOWN = 0.02
LAST_DAYS = 1  # days left in a matchup when a pickup should be for the next one


def pickup_status(
    player: EspnPlayer, builder: OutlookBuilder, matchup_period: MatchupPeriod | None = None
) -> dict[str, Any]:
    """Whether a player can be added now, and their games in a matchup (by default the current one)."""
    data = builder.data
    outlook, _ = builder.build(player)
    try:
        days = data.calendar.days_in_matchup(matchup_period or data.league.currentMatchupPeriod)
    except ValueError:  # the season is over
        days = ()
    games: int | None = sum(outlook.can_play(d) for d in days)
    waiver = (data.waivers or {}).get(player.playerId)
    if waiver is None:
        return {"usable_games_this_matchup": games}
    if waiver.clears_at is None:
        return {
            "usable_games_this_matchup": None,
            "waivers": {"clears": None, "caveat": "On waivers; ESPN gave no clear date. Check ESPN first."},
        }
    caveat = f"On waivers until {waiver.clears_at:%a %b %d, %I:%M %p} ET. Needs a claim, which another team may win."
    if not games:
        caveat += " Cannot help in this matchup."
    return {
        "usable_games_this_matchup": games,
        "waivers": {"clears": waiver.clears_at.isoformat(), "caveat": caveat},
    }


# --------------------------------------------------------------------------- #
# The tool                                                                    #
# --------------------------------------------------------------------------- #


def suggest_pickups(
    data: LeagueData,
    team: EspnTeam,
    position: Position | None,
    keep: Sequence[str],
    return_dates: Mapping[str, str] | None,
    limit: int,
    now: dt.datetime | None = None,
    matchup_period: MatchupPeriod | None = None,
    avoid: Sequence[str] = (),
) -> dict[str, Any]:
    """The best single add/drop for a matchup: the current one, or a later one named by ``matchup_period``.

    ``avoid`` names free agents to leave out, so the plan and stashes are worked out without them.
    """
    require_category_league(data)
    pool = {p.playerId: p for p in data.league.free_agents(size=POOL_SIZE, position=position)}
    avoided = ids_to_avoid(data, pool, avoid)
    builder = make_builder(data, "blend", return_dates, tuple(pool.values()), now)
    sides = forecast_sides(data, team, matchup_period, builder)
    worthless = builder.baseline.total(dict.fromkeys((*data.categories, "FGM", "FGA", "FTM", "FTA"), 0.0))
    # Someone out for the season has nothing left to lose, so they are the first to drop.
    roster = tuple(
        p if p.plays_again else replace(p, value=worthless) for p in active_players(sides.mine.players)
    )
    week = make_week(data, team, sides)
    available, notes = builder.build_all(p for i, p in pool.items() if i not in avoided)
    waivers = data.waivers or {}
    protected = ids_to_keep(team, keep)

    def best(players: Sequence[PlayerOutlook]) -> tuple[Pickup, ...]:
        candidates = shortlist(players, sides.periods, worthless)
        return rank_pickups(roster, candidates, week, data.roster_spots, protected)

    addable = [p for p in available if p.player_id not in waivers]
    ranked = best(addable)
    free = ranked[:limit]
    claims = best([p for p in available if p.player_id in waivers])[:limit]
    season = SeasonCost(data, team, builder)
    moves = data.move_summary(team.team_id, sides.matchup_period)
    adds_left = moves["left_this_matchup"] if moves else None
    choices = Choices(roster, addable, ranked, week, data.roster_spots, protected, worthless, adds_left)
    strategy = game_plan(data, team, sides, builder, choices, season.change, limit)
    everyone = [p for t in data.league.teams for p in t.roster] + list(pool.values())

    def describe(pickup: Pickup) -> dict[str, Any]:
        player = pool[pickup.add.player_id]
        return {
            "add": {
                "name": player.name,
                "nba_team": player.proTeam,
                "eligible_positions": sorted(pickup.add.slots),
                "injury_status": player.injuryStatus,
                **pickup_status(player, builder, sides.matchup_period),
                "game_dates": [
                    data.calendar.date_of(d).isoformat() for d in sides.periods if pickup.add.can_play(d)
                ],
            },
            "drop": pickup.drop.name if pickup.drop else None,
            **_gain(pickup, data.categories),
            "if_kept_all_season": season.change(pickup),
            "role": describe_role(player, everyone, data, sides.all_periods[-1]),
        }

    can_drop = len(roster) < data.roster_spots or any(p.player_id not in protected for p in roster)
    worth_it = [p for p in (*free, *claims) if p.worth_a_move]
    named = {p.add.name for p in (*free, *claims)} | {p.name for p in roster}
    named |= {s["add"] for s in strategy["stashes"]}
    advice = (
        no_adds_left(moves)
        or _lopsided_advice(strategy, can_drop)
        or _advice(free, claims, bool(worth_it), can_drop, strategy)
    )
    same = _interchangeable(free)
    if same and free[0].worth_a_move:
        advice += f" {', '.join(same)} are within 1 point of each other, so any of them will do."
    return {
        "as_of": sides.as_of,
        "matchup_period": sides.matchup_period,
        "days_remaining": len(sides.periods),
        "win_probability_now": round(week.odds(roster).win_share, 3),
        "moves": moves,
        "advice": advice + _next_matchup_hint(data, sides),
        "strategy": strategy,
        "interchangeable": same,
        **({"avoided": list(avoided.values())} if avoided else {}),
        **timing(data, team, sides, builder.now, builder.today),
        "free_agents": [describe(p) for p in free],
        "on_waivers": [describe(p) for p in claims],
        "basis": (
            "One move at a time; ask again after making it. realistic_gain is the change in that matchup's win "
            f"chance (ties count as half), cut to {PICKUP_GAIN_KEPT:.0%} of the simulated gain because past pickups "
            "delivered about that much. if_kept_all_season is the change in a typical matchup's win chance if the "
            "swap is never undone. in_words uses realistic_gain; "
            + RATING_SCALE
            + ("" if data.waivers is not None else f" {WAIVERS_UNKNOWN}")
        ),
        "assumptions": {
            name: note
            for name, note in (notes_by_name(notes) | sides.mine.report["assumptions"]).items()
            if name in named
        },
        "unsupported_categories": list(data.unsupported_categories),
    }


def recommended_players(result: Mapping[str, Any]) -> list[str]:
    """Everyone ``suggest_pickups`` says to add or drop, most prominent first."""
    strategy = result["strategy"]
    listed = [(p["add"]["name"], p["drop"]) for key in ("free_agents", "on_waivers") for p in result[key]]
    planned = [(m["add"], m["drop"]) for m in (strategy["plan"] or {"moves": []})["moves"]]
    stashed = [(s["add"], s["drop"]) for s in strategy["stashes"]]
    pairs = (*planned, *stashed, *listed)
    return list(dict.fromkeys(name for pair in pairs for name in pair if name))


def _next_matchup_hint(data: LeagueData, sides: MatchupSides) -> str:
    """On the last day of the current matchup, there is little left to gain in it."""
    current = data.league.currentMatchupPeriod
    if sides.matchup_period != current or len(sides.periods) > LAST_DAYS:
        return ""
    try:
        data.calendar.days_in_matchup(MatchupPeriod(current + 1))
    except ValueError:  # no later matchup
        return ""
    return (
        f" This matchup ends after {len(sides.periods)} more day(s). For the next one, call again with "
        f"matchup_period={current + 1}."
    )


def timing(
    data: LeagueData, team: EspnTeam, sides: MatchupSides, now: dt.datetime, today: ScoringPeriod
) -> dict[str, str]:
    """For a later matchup: when it starts, and which matchup an add made now counts toward.

    Once a day's games start, ESPN puts a new add on the roster the next day. So on the last day
    of a matchup, an add made after the first tip-off counts toward the next one.
    """
    current = data.league.currentMatchupPeriod
    if sides.matchup_period == current:
        return {}
    start = data.calendar.date_of(sides.all_periods[0])
    moves = data.move_summary(team.team_id)
    left = moves["left_this_matchup"] if moves else None
    now_limit = "" if left is None else f" ({left} left)"
    begins = f"Matchup {sides.matchup_period} starts {start.isoformat()}."
    tip = data.first_tip(today)
    last_day = data.calendar.days_in_matchup(current)[-1] == today
    following = sides.matchup_period == current + 1
    if not (last_day and following and tip):
        return {
            "timing": f"{begins} Adds made before then count toward matchup {current}{now_limit}, so make these "
            "on or after that date."
        }
    if now >= tip:
        return {
            "timing": f"{begins} Today's games have started, so adds made now take effect {start.isoformat()} "
            f"and count toward matchup {sides.matchup_period}."
        }
    at = f"{tip.strftime('%I:%M %p').lstrip('0')} ET"
    return {
        "timing": f"{begins} Adds made before {at} today count toward matchup {current}{now_limit}; adds made "
        f"after that count toward matchup {sides.matchup_period}."
    }


def ids_to_keep(team: EspnTeam, names: Sequence[str]) -> frozenset[int]:
    by_name = {p.name.casefold(): p.playerId for p in team.roster}
    unknown = [n for n in names if n.strip().casefold() not in by_name]
    if unknown:
        raise ValueError(f"Not on {team.team_name}: {', '.join(unknown)}. Use full names.")
    return frozenset(by_name[n.strip().casefold()] for n in names)


def ids_to_avoid(data: LeagueData, pool: Mapping[int, EspnPlayer], names: Sequence[str]) -> dict[int, str]:
    """Free agents to leave out, by id. A name ESPN does not know is an error, so a typo cannot pass unnoticed."""
    wanted = {n.strip().casefold(): n.strip() for n in names}
    known = {k.casefold() for k in data.league.player_map if isinstance(k, str)}
    known |= {p.name.casefold() for p in pool.values()}
    if unknown := [name for key, name in wanted.items() if key not in known]:
        raise ValueError(f"Not an available player: {', '.join(unknown)}. Use full names.")
    return {i: p.name for i, p in pool.items() if p.name.casefold() in wanted}


def _gain(pickup: Pickup, categories: Sequence[str]) -> dict[str, Any]:
    def share(odds: MatchupOdds, category: str) -> float:
        return odds.category_win[category] + odds.category_tie[category] / 2

    change = {c: share(pickup.after, c) - share(pickup.before, c) for c in categories}
    return {
        "realistic_gain": round(pickup.realistic_gain, 3),
        "worth_a_move": pickup.worth_a_move,
        "in_words": in_words(
            pickup.before, pickup.after, categories, gain=pickup.realistic_gain, matchup="this matchup"
        ),
        **(
            {}
            if pickup.worth_a_move
            else {"note": "Too small to matter. Gains this size rarely changed results."}
        ),
        "category_changes": {c: round(v, 3) for c, v in change.items() if abs(v) >= CATEGORY_CHANGE_SHOWN},
    }


def no_adds_left(moves: Mapping[str, int | None] | None) -> str | None:
    if not moves or moves["left_this_matchup"] != 0:
        return None
    used, limit, season = (moves[k] for k in ("used_this_matchup", "limit_this_matchup", "season_limit"))
    if limit is not None and used is not None and used >= limit:
        return (
            f"No adds left in this matchup: {used} of {limit} used. ESPN will refuse another until the next "
            "matchup starts, so the players below are for reference only."
        )
    return f"No adds left this season: all {season} used. The players below are for reference only."


def _interchangeable(ranked: Sequence[Pickup]) -> list[str]:
    """The best pickup and those too close to it to tell apart, or nobody if it stands out."""
    names = [p.add.name for p in ranked if ranked[0].realistic_gain - p.realistic_gain < COIN_FLIP_GAP]
    return names if len(names) > 1 else []


def _lopsided_advice(strategy: Mapping[str, Any], can_drop: bool) -> str | None:
    """In a lopsided week, how much a pickup helps this week is the wrong question."""
    if not can_drop or strategy["recommendation"] == "push":
        return None
    if strategy["recommendation"] == "swing":
        return f"{strategy['why']} strategy.plan lists the moves." if strategy["plan"] else strategy["why"]
    if any(s["worth_a_move"] for s in strategy["stashes"]):
        return f"{strategy['why']} strategy.stashes lists them."
    advice = (
        f"{strategy['why']} No free agent helps next week enough to matter, though, so standing pat is fine."
    )
    lasting = next((s for s in strategy["stashes"] if (s["if_kept_all_season"] or 0) > 0), None)
    if lasting:
        drop = f" for {lasting['drop']}" if lasting["drop"] else ""
        advice += (
            f" If an add would go unused, the best small upgrade is {lasting['add']}{drop}: "
            f"{100 * lasting['realistic_gain']:+.0f} points in matchup {lasting['helps_matchup']}, "
            f"{100 * lasting['change_this_matchup']:+.0f} in this one."
        )
    return advice


def _advice(
    free: Sequence[Pickup],
    claims: Sequence[Pickup],
    worth_it: bool,
    can_drop: bool,
    strategy: Mapping[str, Any],
) -> str:
    if not can_drop:
        return "Nobody can be dropped: every player is on the keep list."
    if not free and not claims:
        return "Stand pat: no available player improves this week's chances."
    plan = strategy["plan"]
    together = bool(plan) and plan["worth_making"] and len(plan["moves"]) > 1
    if not worth_it:
        if together:
            return "No single move matters much, but the moves in strategy.plan do when made together."
        return "Standing pat is fine: every available gain is too small to matter."
    return (
        "Moves marked worth_a_move are big enough to matter. Weigh them against the cost if kept all season."
        + (" strategy.plan is the best way to use the adds left together." if together else "")
    )


class SeasonCost:
    """What a swap does to a typical matchup for the rest of the season."""

    def __init__(self, data: LeagueData, team: EspnTeam, builder: OutlookBuilder) -> None:
        self._rules = RosterRules(data.slot_counts, data.roster_spots, data.ir_spots)
        self._today = builder.today
        self._team_id = team.team_id
        rosters = {t.team_id: builder.build_all(t.roster)[0] for t in data.league.teams}
        self._mine = rosters[team.team_id]
        fits = {tid: fit_roster(players, self._rules, (), self._today) for tid, players in rosters.items()}
        frames = season_frames(data, builder.today)
        self._model = (
            SeasonModel(fits, self._rules, frames[0], data.categories, PICKUP_SIMULATIONS) if frames else None
        )
        self._before = self._odds(self._mine)

    def _odds(self, players: Sequence[PlayerOutlook]) -> float:
        if self._model is None:
            return 0.0
        fit = fit_roster(players, self._rules, (), self._today)
        return self._model.odds(self._team_id, fit).win_share

    def change(self, pickup: Pickup) -> float | None:
        return self.swap([pickup.add], [pickup.drop] if pickup.drop else [])

    def swap(self, added: Sequence[PlayerOutlook], dropped: Sequence[PlayerOutlook]) -> float | None:
        """The change in a typical matchup's win chance if several moves are never undone."""
        if self._model is None:
            return None
        gone = {p.player_id for p in dropped}
        kept = [p for p in self._mine if p.player_id not in gone]
        return round(self._odds((*kept, *(replace(p, on_ir=False) for p in added))) - self._before, 3)
