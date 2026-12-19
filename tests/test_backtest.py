"""The backtest must not peek at games that had not been played yet."""

import pytest

import history
import replay
from conftest import stat_line
from fantasy_basketball_mcp.projection import PlayerOutlook
from history import STAT_IDS, Player, add_up, known_rates, missed_in_a_row
from pickups import rated_like_the_app
from replay import BENCHED, margin_of_error, outcome, spreadsheet_forecasts, spreadsheet_total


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


def test_the_spreadsheet_adds_season_averages_to_the_score_so_far(monkeypatch):
    blank = dict.fromkeys(STAT_IDS, 0.0)
    healthy = Player(
        frozenset({11}), None, {1: stat_line(PTS=10.0), 2: stat_line(PTS=20.0), 5: stat_line(PTS=99.0)}
    )
    hurt = Player(frozenset({11}), None, {1: stat_line(PTS=10.0), **dict.fromkeys((2, 3, 4, 5), blank)})
    past = history.League({11: 2}, ("PTS",), {}, [], {5: {1: [(1, 11), (2, 11), (3, history.IR_SLOT)]}})
    monkeypatch.setattr(replay, "league", lambda _: past)
    monkeypatch.setattr(replay, "players", lambda _: {1: healthy, 2: hurt, 3: healthy})
    assert spreadsheet_total(2026, 1, [5], stat_line(PTS=100.0))["PTS"] == 115.0


def test_the_spreadsheet_learns_only_from_other_seasons():
    """Leads always won in 2025 and always lost in 2026, so each season teaches the other the wrong lesson."""
    rows = [{"season": s, "spreadsheet": 3, "won": w} for s, w in ((2025, 1.0), (2026, 0.0))]
    first, second = spreadsheet_forecasts(rows)
    assert first["forecast"] == 0.5  # from 2026, where a lead was worth nothing
    assert second["forecast"] > 0.95


def test_asking_for_a_season_that_is_not_downloaded_stops_early(monkeypatch):
    monkeypatch.setattr(history, "downloaded_seasons", lambda _: [2025, 2026])
    assert history.chosen_seasons("league", None) == [2025, 2026]
    assert history.chosen_seasons("league", [2026]) == [2026]
    with pytest.raises(SystemExit, match="2019"):
        history.chosen_seasons("league", [2019])
