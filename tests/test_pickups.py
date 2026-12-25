"""Who to add, who to drop, and whether it is worth it."""

import datetime as dt
from dataclasses import replace

import pytest
from espn_api.basketball.constant import PRO_TEAM_MAP

from conftest import NOW, YEAR, league_settings, make_player, raw_teams, stat_line, tipoff_ms
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.constants import PICKUP_GAIN_KEPT
from fantasy_basketball_mcp.espn import build_league_data
from fantasy_basketball_mcp.injuries import InjuryReport
from fantasy_basketball_mcp.pickups import suggest_pickups
from fantasy_basketball_mcp.roles import describe_role
from fantasy_basketball_mcp.season import NBA_TIMEZONE
from fantasy_basketball_mcp.waivers import Waiver


def suggest(data, keep=(), position=None, dates=None, limit=3, avoid=()):
    data = data if data.waivers is not None else replace(data, waivers={})
    return suggest_pickups(data, data.league.teams[0], position, keep, dates, limit, NOW, avoid=avoid)


@pytest.fixture
def star_available(data):
    data.league.agents[0] = make_player(900, "Star Agent", scale=2.0, slot="")
    return data


def test_best_pickup_names_the_drop_and_both_costs(star_available):
    best = suggest(star_available)["free_agents"][0]
    assert best["add"]["name"] == "Star Agent"
    assert best["add"]["usable_games_this_matchup"] == 2
    assert best["drop"] in {"Player 101", "Player 102", "Player 103"}
    assert best["realistic_gain"] > 0
    assert best["worth_a_move"]
    assert best["if_kept_all_season"] > 0


def test_gains_are_cut_to_what_past_pickups_delivered(star_available, monkeypatch):
    shown = suggest(star_available)["free_agents"][0]["realistic_gain"]
    monkeypatch.setattr("fantasy_basketball_mcp.ranking.PICKUP_GAIN_KEPT", 1.0)
    raw = suggest(star_available)["free_agents"][0]["realistic_gain"]
    assert shown == pytest.approx(raw * PICKUP_GAIN_KEPT, abs=0.002)


def test_worse_players_mean_stand_pat(data):
    result = suggest(data)
    assert result["free_agents"] == []
    assert "Stand pat" in result["advice"]


def test_small_gains_are_labelled(star_available, monkeypatch):
    monkeypatch.setattr("fantasy_basketball_mcp.ranking.WORTHWHILE_PICKUP_GAIN", 1.1)
    result = suggest(star_available)
    assert not result["free_agents"][0]["worth_a_move"]
    assert "Too small" in result["free_agents"][0]["note"]
    assert "Standing pat is fine" in result["advice"]


def test_kept_players_are_never_dropped(star_available):
    keep = ["Player 101", "player 102", "Player 103"]
    assert suggest(star_available, keep)["free_agents"][0]["drop"] == "Player 100"
    with pytest.raises(ValueError, match="Not on Team 1"):
        suggest(star_available, ["Nobody"])


def test_keeping_everyone_leaves_nothing_to_do(star_available):
    result = suggest(star_available, [f"Player 10{i}" for i in range(4)])
    assert result["free_agents"] == []
    assert "keep list" in result["advice"]


def test_avoided_players_are_left_out_of_every_number(star_available):
    """The plan is worked out again without them, not just edited."""
    star_available.league.agents[1] = make_player(901, "Second Star", scale=1.6, slot="")
    result = suggest(star_available, avoid=[" star agent "])
    assert result["avoided"] == ["Star Agent"]
    assert result["free_agents"][0]["add"]["name"] == "Second Star"
    assert "Star Agent" not in {m["add"] for m in result["strategy"]["plan"]["moves"]}
    star_available.league.agents.pop(0)
    without = suggest(star_available)
    assert result["strategy"]["plan"] == without["strategy"]["plan"]
    assert "avoided" not in without


def test_avoiding_a_waiver_player_removes_the_claim(star_available):
    data = replace(star_available, waivers={900: Waiver(dt.datetime(2026, 12, 19, 3, tzinfo=NBA_TIMEZONE))})
    assert suggest(data)["on_waivers"]
    assert suggest(data, avoid=["Star Agent"])["on_waivers"] == []


def test_a_misspelled_player_to_avoid_is_an_error(star_available):
    with pytest.raises(ValueError, match="Not an available player: Star Agnet"):
        suggest(star_available, avoid=["Star Agnet"])


def test_season_ending_injury_is_the_first_drop(star_available):
    star_available.league.teams[0].roster[0].injuryStatus = "OUT"
    best = suggest(star_available, dates={"Player 100": "2027-06-01"})["free_agents"][0]
    assert best["drop"] == "Player 100"


def test_open_spot_needs_no_drop(star_available):
    star_available.league.teams[0].roster.pop()
    assert suggest(star_available)["free_agents"][0]["drop"] is None


def test_waiver_players_are_separate_and_count_only_later_games(star_available):
    def on_waivers_until(day):
        clears = dt.datetime(2026, 12, day, 3, tzinfo=NBA_TIMEZONE)
        return suggest(replace(star_available, waivers={900: Waiver(clears)}))

    claim = on_waivers_until(19)["on_waivers"][0]["add"]
    assert (claim["name"], claim["usable_games_this_matchup"]) == ("Star Agent", 1)
    assert "another team may win" in claim["waivers"]["caveat"]
    too_late = on_waivers_until(21)
    assert too_late["on_waivers"] == too_late["free_agents"] == []


def test_injured_free_agents_are_not_suggested(star_available):
    star_available.league.agents[0].injuryStatus = "OUT"
    assert suggest(star_available)["free_agents"] == []


# --- a later matchup --------------------------------------------------------

NEXT_WEEK = 10
SUNDAY = dt.datetime(2026, 12, 20, 12, 0, tzinfo=NBA_TIMEZONE)  # last day of matchup 9


@pytest.fixture
def star_next_week(league):
    """A free agent whose NBA team has no games left this week but plays every day of the next one."""
    team = 3
    league.pro_schedule[team] = {str(day): [{"date": tipoff_ms(day)}] for day in range(63, 70)}
    league.agents[0] = make_player(900, "Next Week Star", scale=2.0, slot="", team=PRO_TEAM_MAP[team])
    return build_league_data(
        league, Config(league_id=1, year=YEAR, team_id=1), league_settings(), raw_teams()
    )


def suggest_for(data, matchup_period, now=NOW):
    data = replace(data, waivers={})
    return suggest_pickups(data, data.league.teams[0], None, (), None, 3, now, matchup_period)


def test_a_later_matchup_counts_its_own_games(star_next_week):
    assert suggest_for(star_next_week, None)["free_agents"] == []
    result = suggest_for(star_next_week, NEXT_WEEK)
    best = result["free_agents"][0]
    assert (result["matchup_period"], result["days_remaining"]) == (NEXT_WEEK, 7)
    assert (best["add"]["name"], best["add"]["usable_games_this_matchup"]) == ("Next Week Star", 7)
    assert best["worth_a_move"]


def test_a_later_matchup_has_its_own_add_limit(star_next_week):
    result = suggest_for(star_next_week, NEXT_WEEK)
    assert result["moves"]["used_this_matchup"] == 0
    assert result["moves"]["left_this_matchup"] == 4
    assert "2026-12-21" in result["timing"]
    assert "count toward matchup 9" in result["timing"]


def test_the_last_day_points_to_the_next_matchup(star_next_week):
    assert "matchup_period" not in suggest_for(star_next_week, None)["advice"]
    star_next_week.league.scoringPeriodId = 62  # Sunday
    assert f"matchup_period={NEXT_WEEK}" in suggest_for(star_next_week, None, SUNDAY)["advice"]
    assert "timing" not in suggest_for(star_next_week, None)


def test_on_the_last_day_adds_count_toward_this_matchup_until_games_start(star_next_week):
    star_next_week.league.scoringPeriodId = 62  # Sunday, the first game tips at 7 PM
    timing = suggest_for(star_next_week, NEXT_WEEK, SUNDAY)["timing"]
    assert "before 7:00 PM ET today count toward matchup 9" in timing
    assert "after that count toward matchup 10" in timing


def test_after_the_last_days_games_start_adds_count_toward_the_next_matchup(star_next_week):
    star_next_week.league.scoringPeriodId = 62
    timing = suggest_for(star_next_week, NEXT_WEEK, SUNDAY.replace(hour=21))["timing"]
    assert "take effect 2026-12-21 and count toward matchup 10" in timing
    assert "matchup 9" not in timing


def test_each_pickup_is_described_in_words(star_available):
    words = suggest(star_available)["free_agents"][0]["in_words"]
    assert words["overall"].startswith("Your chance of winning this matchup")
    assert words["rating"].endswith("/10")


def test_each_pickup_lists_when_it_plays(star_available):
    add = suggest(star_available)["free_agents"][0]["add"]
    assert add["game_dates"] == ["2026-12-18", "2026-12-20"]  # BOS plays every other day


def test_back_to_backs_show_as_consecutive_dates(star_next_week):
    every_day = suggest_for(star_next_week, NEXT_WEEK)["free_agents"][0]["add"]["game_dates"]
    assert every_day[:2] == ["2026-12-21", "2026-12-22"]
    assert len(every_day) == 7


def test_finished_matchups_are_refused(star_next_week):
    with pytest.raises(ValueError, match="already over"):
        suggest_for(star_next_week, 8)


# --- roles -----------------------------------------------------------------


def role(data, minutes, games=3, others=(), reports=None):
    player = make_player(1, "Riser")
    player.stats[f"{YEAR}_last_7"] = {"avg": stat_line(MIN=minutes), "total": {"GP": games}}
    return describe_role(player, others, replace(data, injuries=reports), 62)


@pytest.mark.parametrize(("minutes", "trend"), [(40, "growing"), (31, "steady"), (18, "shrinking")])
def test_role_compares_recent_minutes_with_the_season(data, minutes, trend):
    assert role(data, minutes)["trend"] == trend


def test_new_roles_are_trusted_more_with_more_games(data):
    assert "37%" in role(data, 40, games=1)["caution"]
    assert "60%" in role(data, 40, games=4)["caution"]


def test_missing_regulars_explain_a_bigger_role(data):
    star = make_player(2, "Hurt Star", status="OUT")
    others = [
        star,
        make_player(3, "Healthy"),
        make_player(4, "Elsewhere", status="OUT", team="NYK"),
        make_player(5, "Bit Part", status="OUT", scale=0.3),
    ]
    reports = {2: InjuryReport(dt.date(2026, 12, 20), "Ankle.")}
    missing = role(data, 40, others=others, reports=reports)["regular_teammates_out"]
    assert [m["name"] for m in missing] == ["Hurt Star"]
    assert missing[0]["could_return_this_matchup"]
    assert role(data, 40, others=others)["regular_teammates_out"][0]["could_return_this_matchup"] is None


def test_role_is_unknown_without_recent_minutes(data):
    assert role(data, 0)["trend"] == "unknown"
