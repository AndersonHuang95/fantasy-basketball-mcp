"""Matchup and trade analysis over the fake league."""

import datetime as dt
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from conftest import NOW, TODAY, make_player, make_team, tipoff_ms
from fantasy_basketball_mcp.analysis import analyze_trade, category_profile, forecast_matchup, make_builder
from fantasy_basketball_mcp.confidence import describe_confidence
from fantasy_basketball_mcp.constants import DEFAULT_OUT_DAYS
from fantasy_basketball_mcp.injuries import InjuryReport
from fantasy_basketball_mcp.trade import fit_roster


def trade(data, give, receive, **kwargs):
    return analyze_trade(data, data.league.teams[0], give, receive, "season", kwargs.get("dates"), NOW)


def test_league_settings_are_parsed(data):
    assert data.slot_counts == {"PG": 1, "G": 1, "UT": 1}
    assert data.roster_spots == 4  # three starters plus one bench, IR excluded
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
    data.league.scoreboard = lambda _=None: [
        NS(
            home_team=team,
            away_team=data.league.teams[1],
            home_team_cats={c: {"score": v * 9 if c != "TO" else 0} for c, v in data.league.banked.items()},
            away_team_cats={c: {"score": v} for c, v in data.league.banked.items()},
        )
    ]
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


def test_player_without_stats_still_fills_a_roster_spot(data):
    data.league.teams[0].roster[3].stats = {}
    result = trade(data, ["Player 101"], ["Player 201"])
    assert result["my_team"]["fills_open_spot_with"] == []
    with pytest.raises(ValueError, match="No stats"):
        trade(data, ["Player 103"], ["Player 200"])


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


# --- trades ---------------------------------------------------------------


def test_lopsided_trade_shows_both_sides(data):
    result = trade(data, ["Player 103"], ["Player 200"])
    assert result["my_team"]["weekly_win_probability"]["change"] > 0
    assert result["partner"]["weekly_win_probability"]["change"] < 0
    assert "hurts the partner" in result["verdict"]


def test_mirror_trade_is_neutral(data):
    result = trade(data, ["Player 101"], ["Player 201"])
    assert result["my_team"]["weekly_win_probability"]["change"] == 0
    assert result["verdict"] == "Roughly neutral for both teams."


def test_uneven_trade_forces_a_drop_and_fills_the_open_spot(data):
    result = trade(data, ["Player 100"], ["Player 201", "Player 202"])
    assert result["my_team"]["must_drop"] == ["Player 103"]
    assert result["partner"]["fills_open_spot_with"] == ["Agent 0"]


def test_depth_does_not_beat_a_star_when_it_sits_on_the_bench(data):
    """The V0 failure: adding up z-scores favours quantity that never starts."""
    star = make_player(100, "Star", scale=2.0)
    data.league.teams[0].roster[0] = star
    result = trade(data, ["Star"], ["Player 200", "Player 201"])
    assert result["my_team"]["weekly_win_probability"]["change"] < 0


def test_long_injury_lowers_trade_value(data):
    healthy = trade(data, ["Player 103"], ["Player 200"])
    data.league.teams[1].roster[0].injuryStatus = "OUT"
    hurt = trade(data, ["Player 103"], ["Player 200"], dates={"Player 200": "2027-01-20"})
    key = "weekly_win_probability"
    assert hurt["my_team"][key]["change"] < healthy["my_team"][key]["change"]
    assert "your input" in hurt["assumptions"]["Player 200"]


@pytest.mark.parametrize(
    ("give", "receive", "message"),
    [
        (["Nobody"], ["Player 200"], "No rostered player"),
        (["Player"], ["Player 200"], "ambiguous"),
        (["Player 200"], ["Player 201"], "not Team 1"),
        (["Player 100"], ["Player 101"], "already on this team"),
        (["Player 100"], ["Player 200", "Player 300"], "one partner"),
        (["Player 100", "player 100"], ["Player 200"], "listed twice"),
    ],
)
def test_invalid_trades_explain_themselves(data, give, receive, message):
    with pytest.raises(ValueError, match=message):
        trade(data, give, receive)


def test_ir_players_are_never_dropped(data):
    builder = make_builder(data, "season", now=NOW)
    roster = [make_player(1, scale=0.1, slot="IR"), *(make_player(i, scale=i / 4) for i in range(2, 5))]
    players, _ = builder.build_all(make_team(1, roster).roster)
    fit = fit_roster(players, 2, [])
    assert [p.player_id for p in fit.dropped] == [2]
    assert 1 in {p.player_id for p in fit.players}


def test_fixture_clock_is_before_tipoff():
    assert tipoff_ms(TODAY) > NOW.timestamp() * 1000


def test_open_spot_goes_to_a_healthy_free_agent(data):
    data.league.agents[0].injuryStatus = "DAY_TO_DAY"
    result = trade(data, ["Player 100"], ["Player 201", "Player 202"])
    assert result["partner"]["fills_open_spot_with"] == ["Agent 1"]
