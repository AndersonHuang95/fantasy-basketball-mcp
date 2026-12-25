"""The backtest that spreads pickups over past weeks."""

from types import SimpleNamespace

import pytest

import streaming
from fantasy_basketball_mcp.schedule import Forecast, Stint, add_moves
from streaming import ANY, APP, DAY_ONE, ONE_SPOT, play_out
from test_schedule import DAYS, Production, games, outlook, start


def test_the_week_is_planned_again_when_a_pickup_is_taken():
    roster = [outlook(1, 9.0), outlook(2, 0.5, [])]
    free = [outlook(10, 3.0, [1, 2]), outlook(11, 3.0, [3, 4]), outlook(12, 2.0, [3, 4])]
    forecast = Forecast(Production())
    schedule, _ = add_moves(start(roster), free, forecast, "one_spot", 1, 4)
    happened, failures = play_out(
        schedule, free, forecast, "one_spot", lambda pid, day: pid == 11 and day >= 3
    )
    assert games(happened) == {1: DAYS, 10: [1, 2], 12: [3, 4]}
    assert failures == 1


def test_planning_again_never_changes_days_already_played():
    roster = [outlook(1, 9.0), outlook(2, 0.5, [])]
    free = [outlook(11, 3.0, [3, 4]), outlook(12, 2.0)]
    schedule = (start(roster)[0], (Stint(roster[1], 1), Stint(free[0], 3)))
    happened, _ = play_out(schedule, free, Forecast(Production()), "one_spot", lambda pid, _: pid == 11)
    assert games(happened) == {1: DAYS, 2: [], 12: [3, 4]}  # known only on day 3


def situation(roster, free):
    return SimpleNamespace(
        key="k", season=2026, roster=roster, candidates=free, week=Production(), days=DAYS,
        result=lambda players: (sum(p.value * len(p.game_periods) for p in players), 0.0),
    )  # fmt: skip


def test_every_way_is_scored_from_the_same_start():
    roster = [outlook(1, 11.0), outlook(2, 0.5)]
    now = situation(roster, [outlook(10, 3.0, [1, 2]), outlook(11, 3.0, [3, 4])])
    trial = streaming.try_ways(now, lambda pid, day: day > 1)
    assert trial.ways[ONE_SPOT].real == trial.first_move  # the second pickup was taken
    assert trial.ways[ONE_SPOT].if_none_failed[0] == pytest.approx(10.0)
    reused = trial.ways[ONE_SPOT]
    assert (reused.failed, reused.dropped, reused.moves, reused.late_moves) == (1, 1, 1, 0)
    assert trial.ways[APP].failed == 0


def test_a_week_that_is_nearly_won_is_left_out():
    assert streaming.try_ways(situation([outlook(1, 24.0)], []), lambda *_: False) is None


def test_other_teams_players_are_taken_but_mine_are_not(monkeypatch):
    past = SimpleNamespace(lineups={1: {7: [(10, 0)], 8: [(11, 0)]}})
    monkeypatch.setattr(streaming, "league", lambda _: past)
    assert streaming.owned_by_others(2026, 7, [1]) == {1: frozenset({11})}


def test_the_report_compares_with_the_apps_plan(capsys):
    def result(won):
        return streaming.Result(1, 0, 1, 0, 0.1, (won, 0.0), (won, 0.0), (won, 0.0))

    ways = {APP: result(0.0), DAY_ONE: result(0.0), ONE_SPOT: result(1.0), ANY: result(0.0)}
    streaming.report([streaming.Trial("k", 2026, 0.5, (0.0, 0.0), ways)])
    out = capsys.readouterr().out.split("THE QUESTION")[1]
    assert "+100.0%" in next(line for line in out.splitlines() if ONE_SPOT in line)
