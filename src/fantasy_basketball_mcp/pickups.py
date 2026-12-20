"""Who to add this week, who to drop for them, and what that costs later."""

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .analysis import (
    MatchupSides,
    active_players,
    forecast_sides,
    make_builder,
    notes_by_name,
    require_category_league,
)
from .constants import PICKUP_GAIN_KEPT, PICKUP_SIMULATIONS, WORTHWHILE_PICKUP_GAIN, Position
from .espn import LeagueData
from .espn_types import EspnPlayer, EspnTeam
from .outlook import OutlookBuilder
from .plain import RATING_SCALE, in_words
from .projection import PlayerOutlook, project_team
from .roles import describe_role
from .season import MatchupPeriod, ScoringPeriod
from .simulation import MatchupOdds, Totals, matchup_odds, sample_weeks
from .trade import RosterRules, SeasonModel, fit_roster
from .trade_tools import season_frames
from .waivers import WAIVERS_UNKNOWN

POOL_SIZE = 150  # most-owned available players
SHORTLIST_BY_RATING = 7
SHORTLIST_BY_GAMES = 8
DROP_CANDIDATES = 3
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
# Ranking (knows nothing about ESPN, so the backtest can use it too)          #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Week:
    """The matchup a pickup has to help win."""

    opponent: Sequence[Totals]  # simulated
    banked: Mapping[str, float]  # what my team has already scored
    periods: Sequence[ScoringPeriod]
    slot_counts: Mapping[str, int]
    categories: Sequence[str]
    seed: str
    simulations: int = PICKUP_SIMULATIONS

    def odds(self, roster: Sequence[PlayerOutlook]) -> MatchupOdds:
        projection = project_team(roster, self.slot_counts, self.periods).with_pickups(len(self.periods))
        # The same seed for every version of the roster, so differences are not luck.
        mine = sample_weeks(projection, self.seed, self.banked, self.simulations)
        return matchup_odds(mine, self.opponent, self.categories)


@dataclass(frozen=True)
class Pickup:
    add: PlayerOutlook
    drop: PlayerOutlook | None  # None if there is an open spot
    before: MatchupOdds
    after: MatchupOdds

    @property
    def simulated_gain(self) -> float:
        return self.after.win_share - self.before.win_share

    @property
    def realistic_gain(self) -> float:
        """Picking the best of many options also picks the luckiest, so most of the gain is not real."""
        return self.simulated_gain * PICKUP_GAIN_KEPT

    @property
    def worth_a_move(self) -> bool:
        return self.simulated_gain >= WORTHWHILE_PICKUP_GAIN


def shortlist(
    available: Sequence[PlayerOutlook], periods: Sequence[ScoringPeriod], worthless: float
) -> tuple[PlayerOutlook, ...]:
    """The best players per game, and those whose games left add up to the most.

    ``worthless`` is the rating of a player who produces nothing.
    """
    games = {p.player_id: sum(p.can_play(d) for d in periods) for p in available}
    useful = [p for p in available if games[p.player_id]]
    by_rating = sorted(useful, key=lambda p: p.value, reverse=True)[:SHORTLIST_BY_RATING]
    by_games = sorted(useful, key=lambda p: (p.value - worthless) * games[p.player_id], reverse=True)
    chosen = {p.player_id: p for p in (*by_rating, *by_games[:SHORTLIST_BY_GAMES])}
    return tuple(chosen.values())


def rank_pickups(
    roster: Sequence[PlayerOutlook],
    candidates: Sequence[PlayerOutlook],
    week: Week,
    active_spots: int,
    keep: Collection[int] = (),
) -> tuple[Pickup, ...]:
    """The best drop for each candidate, biggest gain first. Moves that do not help are left out.

    ``roster`` excludes injured reserve.
    """
    before = week.odds(roster)
    droppable = sorted((p for p in roster if p.player_id not in keep), key=lambda p: p.value)
    drops: Sequence[PlayerOutlook | None] = droppable[:DROP_CANDIDATES]
    if len(roster) < active_spots:
        drops = [None]
    best = []
    for add in candidates:
        options = [
            Pickup(add, drop, before, week.odds([*(p for p in roster if p is not drop), add]))
            for drop in drops
        ]
        if options:
            best.append(max(options, key=lambda o: o.simulated_gain))
    return tuple(
        sorted((p for p in best if p.simulated_gain > 0), key=lambda p: p.simulated_gain, reverse=True)
    )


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
) -> dict[str, Any]:
    """The best single add/drop for a matchup: the current one, or a later one named by ``matchup_period``."""
    require_category_league(data)
    pool = {p.playerId: p for p in data.league.free_agents(size=POOL_SIZE, position=position)}
    builder = make_builder(data, "blend", return_dates, tuple(pool.values()), now)
    sides = forecast_sides(data, team, matchup_period, builder)
    worthless = builder.baseline.total(dict.fromkeys((*data.categories, "FGM", "FGA", "FTM", "FTA"), 0.0))
    # Someone out for the season has nothing left to lose, so they are the first to drop.
    roster = tuple(
        p if p.plays_again else replace(p, value=worthless) for p in active_players(sides.mine.players)
    )
    week = Week(
        opponent=sample_weeks(
            sides.theirs.projection, f"team-{sides.theirs.team_id}", sides.theirs.so_far, PICKUP_SIMULATIONS
        ),
        banked=sides.mine.so_far,
        periods=sides.periods,
        slot_counts=data.slot_counts,
        categories=data.categories,
        seed=f"team-{team.team_id}",
    )
    available, notes = builder.build_all(pool.values())
    waivers = data.waivers or {}
    protected = _ids_to_keep(team, keep)

    def best(players: Sequence[PlayerOutlook]) -> tuple[Pickup, ...]:
        candidates = shortlist(players, sides.periods, worthless)
        return rank_pickups(roster, candidates, week, data.roster_spots, protected)[:limit]

    free = best([p for p in available if p.player_id not in waivers])
    claims = best([p for p in available if p.player_id in waivers])
    season = _SeasonCost(data, team, builder) if free or claims else None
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
            "if_kept_all_season": season.change(pickup) if season else None,
            "role": describe_role(player, everyone, data, sides.all_periods[-1]),
        }

    can_drop = len(roster) < data.roster_spots or any(p.player_id not in protected for p in roster)
    worth_it = [p for p in (*free, *claims) if p.worth_a_move]
    named = {p.add.name for p in (*free, *claims)} | {p.name for p in roster}
    moves = data.move_summary(team.team_id, sides.matchup_period)
    advice = _no_adds_left(moves) or _advice(free, claims, bool(worth_it), can_drop)
    return {
        "as_of": sides.as_of,
        "matchup_period": sides.matchup_period,
        "days_remaining": len(sides.periods),
        "win_probability_now": round(week.odds(roster).win_share, 3),
        "moves": moves,
        "advice": advice + _next_matchup_hint(data, sides),
        **_timing(data, team, sides, builder.now, builder.today),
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


def _timing(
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


def _ids_to_keep(team: EspnTeam, names: Sequence[str]) -> frozenset[int]:
    by_name = {p.name.casefold(): p.playerId for p in team.roster}
    unknown = [n for n in names if n.strip().casefold() not in by_name]
    if unknown:
        raise ValueError(f"Not on {team.team_name}: {', '.join(unknown)}. Use full names.")
    return frozenset(by_name[n.strip().casefold()] for n in names)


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


def _no_adds_left(moves: Mapping[str, int | None] | None) -> str | None:
    if not moves or moves["left_this_matchup"] != 0:
        return None
    used, limit, season = (moves[k] for k in ("used_this_matchup", "limit_this_matchup", "season_limit"))
    if limit is not None and used is not None and used >= limit:
        return (
            f"No adds left in this matchup: {used} of {limit} used. ESPN will refuse another until the next "
            "matchup starts, so the players below are for reference only."
        )
    return f"No adds left this season: all {season} used. The players below are for reference only."


def _advice(free: Sequence[Pickup], claims: Sequence[Pickup], worth_it: bool, can_drop: bool) -> str:
    if not can_drop:
        return "Nobody can be dropped: every player is on the keep list."
    if not free and not claims:
        return "Stand pat: no available player improves this week's chances."
    if not worth_it:
        return "Standing pat is fine: every available gain is too small to matter."
    return (
        "Moves marked worth_a_move are big enough to matter. Weigh them against the cost if kept all season."
    )


class _SeasonCost:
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
        if self._model is None:
            return None
        kept = tuple(p for p in self._mine if pickup.drop is None or p.player_id != pickup.drop.player_id)
        return round(self._odds((*kept, replace(pickup.add, on_ir=False))) - self._before, 3)
