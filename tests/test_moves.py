"""Adds used and left, so nobody is told to make a move ESPN will refuse."""

from dataclasses import replace

import pytest

from conftest import NOW, make_player, raw_teams
from fantasy_basketball_mcp.moves import MoveRules, parse_rules, parse_team_moves
from fantasy_basketball_mcp.pickups import suggest_pickups


@pytest.mark.parametrize(
    ("per_day", "limit", "days", "expected"),
    [
        (True, 4 / 7, 7, 4),  # a normal week
        (True, 4 / 7, 6, 3),  # the short first week
        (True, 0.571, 7, 4),  # the same limit, if ESPN ever rounds it
        (True, 0.571, 14, 8),
        (True, 4 / 7, 14, 8),  # a two-week playoff matchup
        (False, 4, 14, 4),
        (False, 0, 7, None),  # ESPN's other way of saying there is no limit
        (False, -1, 7, None),
        (False, None, 7, None),
    ],
)
def test_limit_for_a_matchup(per_day, limit, days, expected):
    assert MoveRules(limit, per_day, None).matchup_limit(days) == expected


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
    }
    assert data.move_summary(None) is None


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
