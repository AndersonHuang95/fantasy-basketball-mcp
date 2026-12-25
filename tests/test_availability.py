"""What the matchup looks like if a doubtful player plays, and if he does not."""

import datetime as dt
from dataclasses import replace

import pytest

from conftest import NOW
from fantasy_basketball_mcp.analysis import forecast_matchup, make_builder
from fantasy_basketball_mcp.availability import activate
from fantasy_basketball_mcp.injuries import InjuryReport
from fantasy_basketball_mcp.plain import chance_in_words


def forecast(data, dates=None, matchup=None):
    return forecast_matchup(data, data.league.teams[0], matchup, "season", dates, NOW)


@pytest.fixture
def star_doubtful(data):
    """The opponent's best player is questionable, and good enough to decide the week."""
    for team in data.league.teams:
        for i, player in enumerate(team.roster):  # identical FT% would be rated on rounding error
            player.stats["2027_total"]["avg"]["FTM"] *= 1 - 0.02 * i
    star = data.league.teams[1].roster[0]
    star.injuryStatus = "DAY_TO_DAY"
    star.stats["2027_total"]["avg"] = {k: v * 1.8 for k, v in star.stats["2027_total"]["avg"].items()}
    return data


def test_healthy_teams_have_nothing_to_report(data):
    assert forecast(data)["availability"]["players"] == []


def test_opponents_star_swings_the_week(star_doubtful):
    result = forecast(star_doubtful, matchup=10)
    (star,) = result["availability"]["players"]
    assert (star["name"], star["side"], star["status"]) == ("Player 200", "opponent", "DAY_TO_DAY")
    assert star["win_chance_if_out"] > result["win_probability"] >= star["win_chance_if_plays"]
    assert 0 < star["share_of_games_assumed"] < 1
    assert star["gap"] == pytest.approx(star["win_chance_if_out"] - star["win_chance_if_plays"], abs=1e-9)
    assert "best_case" not in result["availability"]


@pytest.mark.parametrize("case", ["plays", "out"])
def test_scenarios_match_a_call_with_their_return_dates(star_doubtful, case):
    (star,) = forecast(star_doubtful, matchup=10)["availability"]["players"]
    again = forecast(star_doubtful, star[f"return_dates_if_{case}"], matchup=10)
    assert again["win_probability"] == star[f"win_chance_if_{case}"]
    assert again["availability"]["players"] == []  # the user settled it


def test_my_own_player_swings_the_other_way(star_doubtful):
    star_doubtful.league.teams[0].roster[0].injuryStatus = "QUESTIONABLE"
    result = forecast(star_doubtful, matchup=10)["availability"]
    mine = next(p for p in result["players"] if p["side"] == "mine")
    assert mine["win_chance_if_plays"] > mine["win_chance_if_out"]
    singles = [p[k] for p in result["players"] for k in ("win_chance_if_plays", "win_chance_if_out")]
    assert result["best_case"] >= max(singles)
    assert result["worst_case"] <= min(singles)


def test_a_big_swing_lowers_confidence_and_is_named(star_doubtful):
    unsure = forecast(star_doubtful, matchup=10)
    assert "whether Player 200 plays" in unsure["confidence"]["why"]


def test_the_headline_says_who_the_chance_depends_on(star_doubtful):
    result = forecast(star_doubtful, matchup=10)
    (star,) = result["availability"]["players"]
    said = result["in_words"]
    assert said.startswith(f"{result['win_probability']:.0%} to win")
    assert f"{result['confidence']['level']} confidence" in said
    assert f"Player 200 plays: {star['win_chance_if_plays']:.0%} if he does" in said
    settled = forecast(star_doubtful, star["return_dates_if_out"], matchup=10)
    assert "Player 200" not in settled["in_words"]


def test_the_headline_leaves_out_small_swings():
    said = chance_in_words(0.749, 0.66, 0.84, "medium", ())
    assert said == "75% to win (range 66% to 84%, medium confidence)."


def test_the_headline_never_calls_a_game_over():
    said = chance_in_words(0.999, 0.996, 1.0, "high", [("A Star", 0.999, 0.002)])
    assert said.startswith("over 99% to win (range over 99% to over 99%, high confidence).")
    assert "under 1% if he does not" in said


def test_players_who_cannot_change_this_week_are_left_out(star_doubtful):
    star = star_doubtful.league.teams[1].roster[0]
    star.injuryStatus = "OUT"  # no return date, so assumed out for three weeks
    assert forecast(star_doubtful)["availability"]["players"] == []


@pytest.mark.parametrize("status", ["OUT", "ACTIVE"])
def test_a_star_on_injured_reserve_could_be_activated(star_doubtful, status):
    star = star_doubtful.league.teams[1].roster[0]
    star.injuryStatus, star.lineupSlot = status, "IR"
    data = replace(star_doubtful, injuries={200: InjuryReport(dt.date(2026, 12, 20), "Day to day.")})
    result = forecast(data, matchup=10)
    (report,) = result["availability"]["players"]
    assert report["on_injured_reserve"]
    assert report["share_of_games_assumed"] == 0
    assert report["win_chance_if_out"] == result["win_probability"] > report["win_chance_if_plays"]
    assert "return_dates_if_plays" not in report  # return dates alone would not activate him
    assert "whether Player 200 plays" in result["confidence"]["why"]


def test_activating_someone_on_a_full_roster_costs_the_weakest_player(star_doubtful):
    star = star_doubtful.league.teams[1].roster[0]
    star.injuryStatus, star.lineupSlot = "ACTIVE", "IR"

    def if_plays(spots):
        data = replace(star_doubtful, roster_spots=spots)
        return forecast(data, matchup=10)["availability"]["players"][0]["win_chance_if_plays"]

    # Only three can start, so dropping the fourth player costs nothing and dropping a starter does.
    assert if_plays(4) == if_plays(3) < if_plays(2)  # my chance, so his cost is my gain


def test_the_weakest_other_player_is_dropped(star_doubtful):
    star = star_doubtful.league.teams[1].roster[0]
    star.lineupSlot = "IR"
    builder = make_builder(star_doubtful, "season", now=NOW)
    players, _ = builder.build_all(star_doubtful.league.teams[1].roster)
    assert [p.player_id for p in activate(players, {200}, 3)] == [200, 201, 202]
    assert activate(players, (), 3) == players
    assert activate(players, {100}, 3) == players  # the other team activated someone
