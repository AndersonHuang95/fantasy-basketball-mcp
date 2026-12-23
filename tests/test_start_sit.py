"""Which of these players to start, and whether it matters."""

from dataclasses import replace

import pytest

from conftest import NOW, YEAR, league_settings, make_player, raw_teams
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.espn import build_league_data
from fantasy_basketball_mcp.pickups import suggest_pickups
from fantasy_basketball_mcp.start_sit import compare_starters, evaluate_sitting

ONE_SPOT_SHORT = {"0": 1, "5": 1, "11": 1, "12": 1, "13": 1}  # three starters for a roster of four


def build(league, slots=ONE_SPOT_SHORT):
    return replace(
        build_league_data(
            league, Config(league_id=1, year=YEAR, team_id=1), league_settings(slots), raw_teams()
        ),
        waivers={},
    )


def compare(data, names, date=None, dates=None):
    return compare_starters(data, data.league.teams[0], names, date, dates, NOW)


def set_scales(league, *scales):
    league.teams[0].roster = [make_player(100 + i, scale=s) for i, s in enumerate(scales)]


def test_equal_players_are_a_coin_flip(league):
    set_scales(league, 1.2, 1.1, 0.9, 0.9)
    result = compare(build(league), ["Player 102", "Player 103"])
    assert result["verdict"] == "coin_flip"
    assert result["gap"] < 0.01
    assert "either" in result["in_words"]


def test_a_much_better_player_is_a_clear_choice(league):
    set_scales(league, 1.2, 1.1, 0.2, 2.5)
    result = compare(build(league), ["player 102", "Player 103"])
    assert result["verdict"] == "clear"
    assert [o["start"] for o in result["options"]] == ["Player 103", "Player 102"]
    assert result["options"][0]["win_chance"] - result["options"][1]["win_chance"] == pytest.approx(
        result["gap"], abs=0.002
    )
    assert "Start Player 103" in result["in_words"]


def test_the_named_player_starts_even_if_others_rate_higher(league):
    """Otherwise both options would describe the same lineup and look like a tie."""
    set_scales(league, 2.5, 2.4, 2.3, 0.1)
    result = compare(build(league), ["Player 100", "Player 103"])
    assert result["options"][0]["start"] == "Player 100"
    assert result["gap"] > 0.01


def test_nobody_has_to_sit_when_everyone_fits(league):
    result = compare(build(league, {"0": 1, "11": 4}), ["Player 102", "Player 103"])
    assert result["verdict"] == "start_all"
    assert "no need to choose" in result["in_words"]


def test_a_player_without_a_game_is_not_an_option(league):
    league.teams[0].roster[3].proTeam = "NYK"  # no games in the fake league
    result = compare(build(league), ["Player 102", "Player 103"])
    assert result["verdict"] == "no_choice"
    assert "Player 103" in result["in_words"]


def test_another_day_can_be_compared(league):
    data = build(league)
    assert compare(data, ["Player 102", "Player 103"], "2026-12-20")["date"] == "2026-12-20"
    with pytest.raises(ValueError, match="between"):
        compare(data, ["Player 102", "Player 103"], "2026-12-30")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        compare(data, ["Player 102", "Player 103"], "tomorrow")


def test_only_different_players_on_the_team_can_be_compared(league):
    data = build(league)
    with pytest.raises(ValueError, match="Not on Team 1"):
        compare(data, ["Player 102", "Somebody"])
    with pytest.raises(ValueError, match="two different"):
        compare(data, ["Player 102", "player 102"])


def test_equal_pickups_are_called_interchangeable(league):
    for i in range(2):
        league.agents[i] = make_player(900 + i, f"Star {i}", scale=2.0, slot="")
    data = build(league)
    result = suggest_pickups(data, data.league.teams[0], None, (), None, 3, NOW)
    assert set(result["interchangeable"]) == {"Star 0", "Star 1"}
    assert "within 1 point" in result["advice"]


def test_a_standout_pickup_is_not(league):
    league.agents[0] = make_player(900, "Star", scale=2.5, slot="")
    data = build(league)
    assert suggest_pickups(data, data.league.teams[0], None, (), None, 3, NOW)["interchangeable"] == []


def test_a_third_player_who_should_sit_is_pointed_out(league):
    """Both can start if someone weaker sits. Say so, but still answer the question."""
    set_scales(league, 1.2, 1.1, 1.0, 0.2)
    result = compare(build(league), ["Player 101", "Player 102"])
    assert result["verdict"] in ("coin_flip", "lean", "clear")
    assert result["best_lineup"] == "The best lineup by overall value starts both and sits Player 103."


# --- sitting someone and leaving the spot empty -------------------------------


def sitting(data, names=None, date=None):
    return evaluate_sitting(data, data.league.teams[0], names, date, None, NOW)


def test_sitting_a_good_player_hurts(league):
    result = sitting(build(league), ["Player 100"])
    assert result["options"][0]["change"] < 0
    assert result["verdict"] == "play_everyone"
    assert "Play everyone" in result["in_words"]


def test_sitting_a_turnover_machine_can_help(league):
    """One player does nothing but turn it over."""
    waste = make_player(103, scale=0.01, TO=4.0, MIN=30.0)
    waste.stats[f"{YEAR}_projected"] = waste.stats[f"{YEAR}_total"]
    league.teams[0].roster[3] = waste
    league.live = {1: {**league.banked, "TO": 8}, 2: league.banked}  # a turnover lead to protect
    result = sitting(build(league, {"0": 1, "11": 4}), ["Player 103"])
    option = result["options"][0]
    assert option["change"] > 0
    before, after = (int(n.rstrip("%")) for n in option["category_odds"]["TO"].split(" → "))
    assert after > before


def test_every_starter_is_checked_by_default(league):
    result = sitting(build(league))
    assert len([o for o in result["options"] if len(o["sit"]) == 1]) == 3
    assert "all" not in str(result["options"][0]["sit"])


def test_sitting_several_is_also_checked_together(league):
    options = sitting(build(league), ["Player 100", "Player 101"])["options"]
    assert ["Player 100", "Player 101"] in [o["sit"] for o in options]


def test_sitting_someone_who_is_not_starting_changes_nothing(league):
    result = sitting(build(league), ["Player 103"])
    assert result["options"] == []
    assert "Player 103" in result["in_words"]
