"""The backtest must not peek at games that had not been played yet."""

import pytest

from conftest import stat_line
from fantasy_basketball_mcp.projection import PlayerOutlook
from history import STAT_IDS, Player, add_up, known_rates, missed_in_a_row
from pickups import rated_like_the_app
from replay import BENCHED, margin_of_error, outcome


def player(days, future_points=15.0):
    blank = dict.fromkeys(STAT_IDS, 0.0)
    games = {d: stat_line() if d in days else blank for d in range(1, 21)}
    games |= {d: stat_line(PTS=future_points) for d in range(21, 30)}
    return Player(frozenset({11}), stat_line(), games)


def test_forecasts_ignore_games_not_yet_played():
    days = range(1, 21)
    assert known_rates(player(days), 21) == known_rates(player(days, future_points=99.0), 21)
    assert known_rates(player(days, 99.0), 25)["PTS"] > known_rates(player(days, 99.0), 21)["PTS"]


def test_missed_games_are_counted_back_from_today():
    assert missed_in_a_row(player(range(1, 18)), 21) == 3
    assert missed_in_a_row(player(range(1, 21)), 21) == 0


def test_percentages_come_from_total_shots():
    total = add_up([stat_line(FGM=1.0, FGA=1.0), stat_line(FGM=1.0, FGA=9.0)])
    assert total["FG%"] == pytest.approx(0.2)


def test_fewer_turnovers_win_the_replay_too():
    assert outcome({"TO": 5, "PTS": 10}, {"TO": 9, "PTS": 10}, ("TO", "PTS")) == 1.0
    assert outcome({"TO": 5, "PTS": 9}, {"TO": 9, "PTS": 10}, ("TO", "PTS")) == 0.5


def test_related_results_widen_the_margin():
    separate = [(str(i), float(i % 2)) for i in range(100)]
    related = [(str(i // 20), float((i // 20) % 2)) for i in range(100)]
    average, margin = margin_of_error(separate)
    assert average == 0.5
    assert margin < margin_of_error(related)[1]


def test_an_injured_star_keeps_their_rating():
    """Otherwise the pickup backtest would drop stars, which the app never does."""
    star = PlayerOutlook(1, "Star", frozenset({11}), {}, 8.0 - BENCHED, frozenset({5}), missed_games=4)
    fixed = rated_like_the_app([star], [5, 6])[0]
    assert fixed.value == 8.0
    assert not fixed.can_play(5)
