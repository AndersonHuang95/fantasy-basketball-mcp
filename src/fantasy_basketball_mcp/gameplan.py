"""How to use the adds left: a set of moves for this matchup, or players to stash for the next one."""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any

from .analysis import MatchupSides, forecast_sides, may_punt, scores_each_category
from .constants import MAX_STASH_COST, PICKUP_GAIN_KEPT, PICKUP_SIMULATIONS, WORTHWHILE_PICKUP_GAIN
from .espn import LeagueData
from .espn_types import EspnTeam
from .outlook import OutlookBuilder
from .plain import in_words
from .projection import PlayerOutlook
from .ranking import Pickup, Week, plan_moves, rank_pickups, shortlist, swap_in
from .season import MatchupPeriod
from .simulation import sample_weeks
from .strategy import classify, describe

MAX_PLANNED_ADDS = 4  # when the league has no limit, or a two-week matchup allows more
MATCHUPS_SHOWN = 3  # a stash's games: this matchup and the next two

SeasonChange = Callable[[Pickup], float | None]


@dataclass(frozen=True)
class Choices:
    """What a team can do this matchup."""

    roster: Sequence[PlayerOutlook]  # without injured reserve
    free_agents: Sequence[PlayerOutlook]  # not on waivers
    ranked: Sequence[Pickup]  # the free agents who help this matchup, best first
    week: Week
    active_spots: int
    keep: Collection[int]
    worthless: float  # rating of a player who produces nothing
    adds_left: int | None  # None for no limit


def make_week(
    data: LeagueData, team: EspnTeam, sides: MatchupSides, simulations: int = PICKUP_SIMULATIONS
) -> Week:
    return Week(
        opponent=sample_weeks(
            sides.theirs.projection, f"team-{sides.theirs.team_id}", sides.theirs.so_far, simulations
        ),
        banked=sides.mine.so_far,
        periods=sides.periods,
        slot_counts=data.slot_counts,
        categories=data.categories,
        seed=f"team-{team.team_id}",
        simulations=simulations,
    )


def game_plan(
    data: LeagueData,
    team: EspnTeam,
    sides: MatchupSides,
    builder: OutlookBuilder,
    choices: Choices,
    season_change: SeasonChange,
    limit: int,
) -> dict[str, Any]:
    now = choices.week.odds(choices.roster)
    situation = classify(now.win_share)
    each_category = scores_each_category(data)
    punt_allowed = may_punt(data, sides.matchup_period)
    adds = MAX_PLANNED_ADDS if choices.adds_left is None else min(choices.adds_left, MAX_PLANNED_ADDS)

    moves: tuple[Pickup, ...] = ()
    if situation != "safe_win" or each_category:
        moves = plan_moves(
            choices.roster, choices.ranked, choices.week, choices.active_spots, choices.keep, adds
        )
    gain = moves[-1].after.win_share - now.win_share if moves else 0.0
    best_case = now.win_share + gain * PICKUP_GAIN_KEPT

    lopsided = situation == "safe_win" or (situation == "long_shot" and punt_allowed)
    stashes = (
        _find_stashes(data, team, sides, builder, choices, season_change, limit)
        if lopsided and adds and not each_category
        else []
    )
    strategy = describe(
        now, data.categories, may_punt=punt_allowed, each_category=each_category, best_case=best_case
    )
    all_in = strategy["recommendation"] == "swing"  # a long shot has nothing to lose by trying
    return {
        **strategy,
        "plan": (
            _describe_plan(data, sides, moves, season_change, now.win_share, best_case, all_in)
            if moves
            else None
        ),
        "stashes": stashes,
    }


def _describe_plan(
    data: LeagueData,
    sides: MatchupSides,
    moves: Sequence[Pickup],
    season_change: SeasonChange,
    now: float,
    best_case: float,
    all_in: bool,
) -> dict[str, Any]:
    """Only single pickups were tested, so moves that are each too small do not make a firm plan together."""
    adds_up = moves[-1].after.win_share - now >= WORTHWHILE_PICKUP_GAIN
    all_small = not all_in and not moves[0].worth_a_move  # the first move is the best single one
    return {
        "moves": [
            {
                "add": m.add.name,
                "drop": m.drop.name if m.drop else None,
                "game_dates": [
                    data.calendar.date_of(d).isoformat() for d in sides.periods if m.add.can_play(d)
                ],
                "if_kept_all_season": season_change(m),
            }
            for m in moves
        ],
        "win_chance_now": round(now, 3),
        "win_chance_after": round(best_case, 3),
        "worth_making": adds_up and not all_small,
        **({"optional": True} if adds_up and all_small else {}),
        "basis": (
            "All moves together, cut to the same share of the simulated gain as a single pickup. Only single "
            "pickups were tested on past seasons, so treat the total as an estimate."
        ),
    }


def _find_stashes(
    data: LeagueData,
    team: EspnTeam,
    sides: MatchupSides,
    builder: OutlookBuilder,
    choices: Choices,
    season_change: SeasonChange,
    limit: int,
) -> list[dict[str, Any]]:
    """Free agents who help win the next matchup. A likely winner keeps only those who barely hurt this one."""
    following = MatchupPeriod(sides.matchup_period + 1)
    try:
        later = forecast_sides(data, team, following, builder)
    except ValueError:  # no next matchup, a bye, or a playoff opponent not known yet
        return []
    candidates = shortlist(choices.free_agents, later.periods, choices.worthless)
    ranked = rank_pickups(
        choices.roster, candidates, make_week(data, team, later), choices.active_spots, choices.keep
    )
    now = choices.week.odds(choices.roster).win_share
    leading = classify(now) == "safe_win"
    found: list[dict[str, Any]] = []
    for pickup in ranked:
        cost = choices.week.odds(swap_in(choices.roster, pickup)).win_share - now
        if leading and cost < -MAX_STASH_COST:
            continue
        found.append(
            {
                "add": pickup.add.name,
                "drop": pickup.drop.name if pickup.drop else None,
                "helps_matchup": following,
                "games_by_matchup": _games_by_matchup(data, sides, pickup.add),
                "realistic_gain": round(pickup.realistic_gain, 3),
                "worth_a_move": pickup.worth_a_move,
                "in_words": in_words(
                    pickup.before,
                    pickup.after,
                    data.categories,
                    gain=pickup.realistic_gain,
                    matchup=f"matchup {following}",
                ),
                "change_this_matchup": round(cost, 3),
                "if_kept_all_season": season_change(pickup),
            }
        )
        if len(found) == limit:
            break
    return found


def _games_by_matchup(data: LeagueData, sides: MatchupSides, player: PlayerOutlook) -> dict[int, int]:
    games = {int(sides.matchup_period): sum(player.can_play(d) for d in sides.periods)}
    for number in range(sides.matchup_period + 1, sides.matchup_period + MATCHUPS_SHOWN):
        try:
            days = data.calendar.days_in_matchup(MatchupPeriod(number))
        except ValueError:
            break
        games[number] = sum(player.can_play(d) for d in days)
    return games
