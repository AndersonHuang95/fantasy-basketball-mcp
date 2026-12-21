"""Results in words: which categories a move helps, by how much, and a 1-10 rating."""

import pytest

from fantasy_basketball_mcp.plain import category_table, chance_mark, in_words, rating
from fantasy_basketball_mcp.simulation import MatchupOdds

CATEGORIES = ("PTS", "REB", "AST", "TO")


def odds(win: float, **shares: float) -> MatchupOdds:
    by_category = {c: shares.get(c, 0.5) for c in CATEGORIES}
    return MatchupOdds(win, 0.0, 2.0, by_category, dict.fromkeys(CATEGORIES, 0.0))


@pytest.mark.parametrize(
    ("change", "score"),
    [(0.0, 5), (0.009, 5), (0.015, 6), (0.03, 7), (0.05, 8), (0.07, 9), (0.12, 10),
     (-0.015, 4), (-0.03, 3), (-0.05, 2), (-0.12, 1)],
)  # fmt: skip
def test_rating_is_five_for_no_change_and_climbs_with_the_gain(change, score):
    assert rating(change) == score


def test_names_what_gets_better_and_worse_with_both_chances():
    before = odds(0.49, AST=0.42, TO=0.60, REB=0.50)
    after = odds(0.52, AST=0.55, TO=0.66, REB=0.41, PTS=0.51)
    words = in_words(before, after, CATEGORIES)
    assert words["summary"] == "Raises your odds in assists and turnovers. Lowers them in rebounds."
    assert words["category_odds"] == {"AST": "42% → 55%", "TO": "60% → 66%", "REB": "50% → 41%"}
    assert words["overall"] == "Your chance of winning a typical matchup: 49% → 52% (+3 points)."
    assert words["rating"] == "7/10"


def test_small_category_moves_are_left_out():
    words = in_words(odds(0.5), odds(0.5, PTS=0.51), CATEGORIES)
    assert words["summary"] == "Barely changes any category."
    assert words["category_odds"] == {}
    assert words["rating"] == "5/10"


def test_only_losses_and_the_other_team():
    words = in_words(odds(0.5), odds(0.45, REB=0.40), CATEGORIES, whose="their", matchup="this matchup")
    assert words["summary"] == "Lowers their odds in rebounds."
    assert words["overall"] == "Their chance of winning this matchup: 50% → 45% (-5 points)."
    assert words["rating"] == "2/10"


def test_one_point_is_singular():
    assert in_words(odds(0.5), odds(0.51), CATEGORIES)["overall"].endswith("(+1 point).")


def test_a_shrunk_gain_sets_the_overall_chance():
    """Pickup gains are shrunk, so the overall line uses the gain given, not the raw simulation."""
    words = in_words(odds(0.5), odds(0.6, AST=0.6), CATEGORIES, gain=0.035, matchup="this matchup")
    assert words["overall"] == "Your chance of winning this matchup: 50% → 54% (+4 points)."
    assert words["rating"] == "7/10"


@pytest.mark.parametrize(
    ("chance", "mark"),
    [(0.9, "🟢"), (0.6, "🟢"), (0.59, "🟡"), (0.5, "🟡"), (0.41, "🟡"), (0.4, "🔴"), (0.05, "🔴")],
)  # fmt: skip
def test_chance_is_marked_green_yellow_or_red(chance, mark):
    assert chance_mark(chance) == mark


def test_category_table_lines_up_both_sides_with_a_marked_chance():
    mine = {"PTS": 812.4, "FG%": 0.478, "TO": 98.0}
    theirs = {"PTS": 790.0, "FG%": 0.471, "TO": 92.0}
    chances = {"PTS": 0.62, "FG%": 0.5, "TO": 0.334}
    assert category_table(mine, theirs, chances, ("PTS", "FG%", "TO")) == [
        {"category": "PTS", "you": 812.4, "opponent": 790.0, "your_chance": "🟢 62%"},
        {"category": "FG%", "you": 0.478, "opponent": 0.471, "your_chance": "🟡 50%"},
        {"category": "TO", "you": 98.0, "opponent": 92.0, "your_chance": "🔴 33%"},
    ]
