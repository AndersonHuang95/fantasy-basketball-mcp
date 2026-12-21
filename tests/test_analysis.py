"""Matchup and trade analysis over the fake league."""

import datetime as dt
from dataclasses import replace

import pytest

from conftest import NOW, TODAY, make_player
from fantasy_basketball_mcp.analysis import category_profile, forecast_matchup, make_builder
from fantasy_basketball_mcp.confidence import describe_confidence
from fantasy_basketball_mcp.constants import DEFAULT_OUT_DAYS
from fantasy_basketball_mcp.injuries import InjuryReport


def test_league_settings_are_parsed(data):
    assert data.slot_counts == {"PG": 1, "G": 1, "UT": 1}
    assert (data.roster_spots, data.ir_spots) == (4, 1)  # three starters plus one bench; IR is separate
    assert data.unsupported_categories == ()


# --- weekly ---------------------------------------------------------------


def test_matchup_counts_only_remaining_unstarted_games(data):
    result = forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)
    assert result["dates"] == {"start": "2026-12-14", "end": "2026-12-20"}
    # Fri 60 (tonight) and Sun 62 have games; the fourth player is always benched.
    assert [(p["games"], p["starts"]) for p in result["my_team"]["player_games"]] == [(2, 2)] * 3 + [(2, 0)]
    late = NOW.replace(hour=23)
    after_tipoff = forecast_matchup(data, data.league.teams[0], None, "season", None, late)
    assert after_tipoff["my_team"]["player_games"][0]["games"] == 1


def test_identical_teams_are_a_coin_flip(data):
    result = forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)
    assert result["win_probability"] + result["tie_probability"] / 2 == pytest.approx(0.5, abs=0.04)


def test_injury_lowers_win_probability_and_return_date_restores_it(data):
    team = data.league.teams[0]
    team.roster[0].injuryStatus = "OUT"
    hurt = forecast_matchup(data, team, None, "season", None, NOW)
    healed = forecast_matchup(data, team, None, "season", {"Player 100": "2026-12-18"}, NOW)
    assert "this is a guess" in hurt["my_team"]["assumptions"]["Player 100"]
    assert hurt["my_team"]["player_games"][0]["games"] == 0
    assert hurt["win_probability"] < healed["win_probability"]


def test_win_probability_comes_with_a_range_and_confidence(data):
    result = forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)
    low, high = result["win_probability_range"]
    assert 0 <= low <= result["win_probability"] <= high <= 1
    assert low < high
    assert result["confidence"]["level"] in ("low", "medium", "high")


def test_decided_week_has_high_confidence_unless_something_is_guessed(data):
    team = data.league.teams[0]
    data.league.live[1] = {c: v * 9 if c != "TO" else 0 for c, v in data.league.banked.items()}
    sure = forecast_matchup(data, team, None, "season", None, NOW)
    assert (sure["win_probability"], sure["confidence"]["level"]) == (1.0, "high")
    team.roster[0].injuryStatus = "OUT"
    unsure = forecast_matchup(data, team, None, "season", None, NOW)
    assert unsure["confidence"]["level"] == "medium"
    assert "Player 100" in unsure["confidence"]["why"]
    data.league.pro_schedule[2] = {"60": data.league.pro_schedule[2]["60"]}
    late = NOW.replace(hour=23)  # no games left, so the guess no longer matters
    assert forecast_matchup(data, team, None, "season", None, late)["confidence"]["level"] == "high"
    known = forecast_matchup(data, team, None, "season", {"Player 100": "2026-12-19"}, NOW)
    assert known["confidence"]["level"] == "high"


@pytest.mark.parametrize(
    ("width", "guesses", "level"),
    [
        (0.05, [], "high"),
        (0.15, [], "medium"),
        (0.3, [], "low"),
        (0.05, ["x"], "medium"),
        (0.3, ["x"], "low"),
    ],
)
def test_confidence_follows_the_range(width, guesses, level):
    assert describe_confidence(0.5, 0.5 + width, guesses)["level"] == level


def test_ir_players_do_not_start(data):
    team = data.league.teams[0]
    team.roster[0].lineupSlot = "IR"
    games = forecast_matchup(data, team, None, "season", None, NOW)["my_team"]["player_games"]
    assert games[0] == {"name": "Player 100", "games": 0, "starts": 0, "on_ir": True}


def test_future_matchup_starts_from_zero_and_past_is_rejected(data):
    assert forecast_matchup(data, data.league.teams[0], 10, "season", None, NOW)["days_remaining"] == 7
    with pytest.raises(ValueError, match="already over"):
        forecast_matchup(data, data.league.teams[0], 3, "season", None, NOW)


def test_percentages_survive_a_live_score_without_shot_counts(data):
    """ESPN may send FG% without the makes and attempts behind it."""
    exact = forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)["my_team"]
    for key in ("FGM", "FGA", "FTM", "FTA"):
        del data.league.banked[key]
    estimated = forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)["my_team"]
    assert (exact["shot_volume_estimated"], estimated["shot_volume_estimated"]) == (False, True)
    assert estimated["projected_final"]["FG%"] == pytest.approx(exact["projected_final"]["FG%"], abs=0.01)


def test_points_leagues_are_rejected(data):
    data.league.settings.scoring_type = "H2H_POINTS"
    with pytest.raises(ValueError, match="category league"):
        forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)


def test_bad_return_dates_are_rejected(data):
    for dates, message in (
        ({"Nobody": "2026-12-20"}, "no player named"),
        ({"Player 100": "soon"}, "YYYY-MM-DD"),
    ):
        with pytest.raises(ValueError, match=message):
            make_builder(data, "season", dates, now=NOW)


def outlook(data, status, return_date=None, comment="Sore knee."):
    reports = {1: InjuryReport(dt.date.fromisoformat(return_date), comment)} if return_date else {}
    builder = make_builder(replace(data, injuries=reports), "season", now=NOW)
    result, note = builder.build(make_player(1, status=status))
    return result, note.note


def test_out_player_returns_on_the_reported_date_at_reduced_odds(data):
    player, note = outlook(data, "OUT", "2026-12-25")
    assert (player.available_from, player.missed_games) == (TODAY + 7, 1)
    assert "2026-12-25" in note
    assert "Sore knee." in note


def test_out_player_never_plays_today(data):
    assert outlook(data, "OUT", "2026-12-18")[0].available_from == TODAY + 1


def test_day_to_day_player_may_play_tonight_unless_reported_later(data):
    assert outlook(data, "DAY_TO_DAY")[0].available_from == 0
    assert outlook(data, "DAY_TO_DAY", "2026-12-18")[0].available_from == 0
    assert outlook(data, "DAY_TO_DAY", "2026-12-20")[0].available_from == TODAY + 2


def test_missing_injury_data_is_labelled_a_guess(data):
    player, note = outlook(data, "OUT")
    assert player.available_from == TODAY + DEFAULT_OUT_DAYS
    assert "guess" in note
    _, unavailable = make_builder(data, "season", now=NOW).build(make_player(1, status="OUT"))
    assert "report was unavailable" in unavailable.note


def test_profile_ranks_against_the_league(data):
    data.league.teams[0].roster[0].stats["2027_total"]["avg"]["BLK"] = 9.0
    profile = category_profile(data, 1, make_builder(data, "season", now=NOW))
    assert profile["categories"]["BLK"]["league_rank"] == 1
    assert profile["categories"]["REB"]["league_rank"] == 1  # ties share a rank


def test_matchup_comes_with_a_category_table(data):
    result = forecast_matchup(data, data.league.teams[0], 10, "season", None, NOW)
    table = result["category_table"]
    assert [row["category"] for row in table] == list(data.categories)
    first = table[0]
    category = first["category"]
    assert first["you"] == result["my_team"]["projected_final"][category]
    assert first["opponent"] == result["opponent"]["projected_final"][category]
    chance = round(100 * result["category_win_probability"][category])
    assert first["your_chance"].endswith(f" {chance}%")
    assert "🟢" in result["category_table_key"]
