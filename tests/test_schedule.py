"""Spreading pickups over a week: games only count while a player is on the team."""

from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from fantasy_basketball_mcp.projection import PlayerOutlook
from fantasy_basketball_mcp.schedule import (
    Forecast,
    Stint,
    add_moves,
    added,
    backup_for,
    moves_of,
    next_moves,
    only,
    roster_of,
    start_schedule,
)
from fantasy_basketball_mcp.simulation import MatchupOdds

DAYS = [1, 2, 3, 4]


def outlook(pid, value, games=DAYS):
    return PlayerOutlook(pid, str(pid), frozenset({11}), {}, value, frozenset(games))


@dataclass(frozen=True)
class Production:
    """A week where the win chance is value per game times games, in hundredths."""

    periods: Sequence[int] = tuple(DAYS)
    opponent: Sequence[None] = ()
    simulations: int = 0

    def odds(self, roster):
        return MatchupOdds(sum(p.value * len(p.game_periods) for p in roster) / 100, 0.0, 0.0, {}, {})


def start(roster):
    return tuple((Stint(p, 1),) for p in roster)


def games(schedule):
    return {p.player_id: sorted(p.game_periods) for p in roster_of(schedule, 5)}


def test_players_only_count_games_while_on_the_team():
    spot = (Stint(outlook(1, 1.0), 1), Stint(outlook(10, 2.0), 2), Stint(outlook(11, 2.0), 4))
    assert games((spot,)) == {1: [1], 10: [2, 3], 11: [4]}


def test_someone_dropped_on_day_one_never_plays():
    assert games(((Stint(outlook(1, 1.0), 1), Stint(outlook(10, 2.0), 1)),)) == {10: DAYS}


def test_a_failed_pickup_leaves_the_player_before_them_in_place():
    spot = (Stint(outlook(1, 1.0), 1), Stint(outlook(10, 2.0), 2), Stint(outlook(11, 2.0), 4))
    assert games(only((spot,), lambda _, day: day < 4)) == {1: [1], 10: [2, 3, 4]}


def test_a_spot_is_reused_for_players_with_games_on_different_days():
    roster = [outlook(1, 9.0), outlook(2, 0.5, [])]
    free = [outlook(10, 3.0, [1, 2]), outlook(11, 3.0, [3, 4])]
    planned, gain = add_moves(start(roster), free, Forecast(Production()), "one_spot", 1, 4)
    assert games(planned) == {1: DAYS, 10: [1, 2], 11: [3, 4]}
    assert gain == pytest.approx(0.12)


def test_day_one_moves_all_happen_on_day_one():
    roster = [outlook(i, 1.0) for i in range(1, 5)]
    free = [outlook(10, 3.0, [1, 2]), outlook(11, 3.0, [3, 4])]
    options = list(next_moves(start(roster), free, DAYS, "day_one"))
    assert len(options) == 6  # two players for each of the three weakest
    assert {day for o in options for _, day in added(o)} == {1}


def test_one_spot_never_touches_a_second():
    roster = [outlook(i, 1.0) for i in range(1, 5)]
    first = next(next_moves(start(roster), [outlook(10, 3.0)], DAYS, "one_spot"))
    later = list(next_moves(first, [outlook(11, 3.0)], DAYS, "one_spot"))
    assert later and all(sum(len(spot) > 1 for spot in s) == 1 for s in later)


def test_a_pickup_stays_at_least_a_day():
    planned = ((Stint(outlook(1, 1.0), 1), Stint(outlook(10, 2.0), 1)),)
    options = list(next_moves(planned, [outlook(11, 3.0)], DAYS, "any_day"))
    assert [o[0][-1].first for o in options] == [2, 3, 4]


def test_an_empty_spot_is_filled_before_anyone_is_dropped():
    begin = start_schedule([outlook(1, 0.1)], 1, active_spots=2)
    planned, _ = add_moves(begin, [outlook(10, 3.0)], Forecast(Production()), "any_day", 1, 4)
    assert games(planned) == {1: DAYS, 10: DAYS}
    assert moves_of(planned, 5, 1)[0].drop is None


def test_kept_players_are_never_dropped_but_pickups_can_be():
    roster = [outlook(1, 0.1), outlook(2, 0.2)]
    free = [outlook(10, 3.0, [1, 2]), outlook(11, 3.0, [3, 4])]
    planned, _ = add_moves(start(roster), free, Forecast(Production()), "any_day", 1, 4, keep={1})
    assert games(planned) == {1: DAYS, 10: [1, 2], 11: [3, 4]}


def test_no_move_starts_before_the_first_day_allowed():
    """Once today's games start, an add plays from tomorrow, but the player dropped still plays today."""
    roster = [outlook(1, 0.5)]
    planned, _ = add_moves(start(roster), [outlook(10, 3.0)], Forecast(Production()), "any_day", 2, 4)
    assert games(planned) == {1: [1], 10: [2, 3, 4]}


def test_a_move_can_be_made_once_the_player_dropped_is_done():
    first, second = outlook(10, 3.0, [2]), outlook(11, 3.0, [4])
    planned = ((Stint(outlook(1, 0.1, [3]), 1), Stint(first, 2), Stint(second, 4)),)
    early, late = moves_of(planned, 5, 1)
    assert (early.add, early.day, early.free_from, early.until) == (first, 2, 1, 4)
    assert (late.drop, late.day, late.free_from, late.until) == (first, 4, 3, 5)


def test_the_backup_is_the_next_best_for_the_same_days():
    roster = [outlook(1, 9.0), outlook(2, 0.5, [])]
    free = [outlook(10, 3.0, [1, 2]), outlook(11, 9.0, [4]), outlook(12, 2.0, [2]), outlook(13, 1.0, [1])]
    forecast = Forecast(Production())
    planned = (start(roster)[0], (*start(roster)[1], Stint(free[0], 1), Stint(free[1], 4)))
    move = moves_of(planned, 5, 1)[0]
    assert backup_for(move, planned, free, forecast).player_id == 12
    assert backup_for(move, planned, free[:2], forecast) is None
