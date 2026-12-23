"""Adds used and left, so nobody is told to make a move ESPN will refuse."""

from dataclasses import replace

import pytest

from conftest import NOW, make_player, raw_teams
from fantasy_basketball_mcp.moves import MoveRules, parse_rules, parse_team_moves
from fantasy_basketball_mcp.pickups import suggest_pickups


@pytest.mark.parametrize(
    ("per_day", "limit", "game_days", "expected"),
    [
        (True, 4 / 7, 7, 4),  # a normal week
        (True, 4 / 7, 6, 3),  # the short first week, or a day off such as Christmas Eve
        (True, 4 / 7, 5, 3),  # 2.86: ESPN rounds to the nearest, as 14 real teams found
        (True, 4 / 7, 8, 5),  # 4.57: two playoff weeks around the All-Star break
        (True, 0.571, 7, 4),  # the same limit, if ESPN ever rounds it
        (True, 0.571, 14, 8),
        (True, 4 / 7, 14, 8),  # a two-week playoff matchup
        (False, 4, 14, 4),
        (False, 0, 7, None),  # ESPN's other way of saying there is no limit
        (False, -1, 7, None),
        (False, None, 7, None),
    ],
)
def test_limit_for_a_matchup(per_day, limit, game_days, expected):
    assert MoveRules(limit, per_day, None).matchup_limit(game_days) == expected


def test_settings_without_limits_are_unlimited():
    assert parse_rules({}) == MoveRules(None, False, None)
    assert parse_team_moves([{"id": 1}])[1].season == 0


def test_moves_left_this_matchup(data):
    assert data.move_summary(1) == {
        "used_this_matchup": 1,
        "limit_this_matchup": 4,
        "left_this_matchup": 3,
        "used_this_season": 11,
        "season_limit": None,
        "waiver_rank": 1,
        "limit_note": "4 adds for this matchup. The limit depends on how many days have NBA games, "
        "so check each week.",
    }
    assert data.move_summary(None) is None


def without_games_on(data, *days):
    for games in data.league.pro_schedule.values():
        for day in days:
            games.pop(str(day), None)
    return data


def test_a_day_without_nba_games_lowers_the_limit(data):
    moves = without_games_on(data, 59).move_summary(1)
    assert (moves["limit_this_matchup"], moves["left_this_matchup"]) == (3, 2)
    assert "6 of 7 days" in moves["limit_note"]
    assert "Dec 17" in moves["limit_note"]


def test_an_unpublished_schedule_does_not_mean_no_adds(data):
    assert without_games_on(data, *range(56, 63)).move_summary(1)["limit_this_matchup"] == 4


def test_a_fixed_limit_ignores_days_off(data):
    data = replace(data, move_rules=MoveRules(4, False, None))
    moves = without_games_on(data, 59).move_summary(1)
    assert moves["limit_this_matchup"] == 4
    assert "limit_note" not in moves


def test_upcoming_limits_differ_by_matchup(data):
    limits = without_games_on(data, 65).upcoming_limits()
    assert (limits[9], limits[10], limits[11]) == (4, 3, 4)
    assert 8 not in limits


def test_season_limit_also_counts(data):
    capped = replace(data, move_rules=replace(data.move_rules, per_season=12))
    assert capped.move_summary(1)["left_this_matchup"] == 1


def pickups(data, used):
    data.league.agents[0] = make_player(900, "Star Agent", scale=2.0, slot="")
    data = replace(data, waivers={}, team_moves=parse_team_moves(raw_teams(used)))
    return suggest_pickups(data, data.league.teams[0], None, (), None, 3, NOW)


def test_pickups_say_when_no_moves_are_left(data):
    result = pickups(data, used=4)
    assert result["moves"]["left_this_matchup"] == 0
    assert "No adds left" in result["advice"]
    assert "4 of 4" in result["advice"]


def test_pickups_are_advised_while_moves_remain(data):
    result = pickups(data, used=3)
    assert result["moves"]["left_this_matchup"] == 1
    assert "big enough to matter" in result["advice"]
