"""Who to add, who to drop, and whether it is worth it."""

import datetime as dt
from dataclasses import replace

import pytest

from conftest import NOW, YEAR, make_player, stat_line
from fantasy_basketball_mcp.constants import PICKUP_GAIN_KEPT
from fantasy_basketball_mcp.injuries import InjuryReport
from fantasy_basketball_mcp.pickups import suggest_pickups
from fantasy_basketball_mcp.roles import describe_role
from fantasy_basketball_mcp.season import NBA_TIMEZONE
from fantasy_basketball_mcp.waivers import Waiver


def suggest(data, keep=(), position=None, dates=None, limit=3):
    data = data if data.waivers is not None else replace(data, waivers={})
    return suggest_pickups(data, data.league.teams[0], position, keep, dates, limit, NOW)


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
    monkeypatch.setattr("fantasy_basketball_mcp.pickups.PICKUP_GAIN_KEPT", 1.0)
    raw = suggest(star_available)["free_agents"][0]["realistic_gain"]
    assert shown == pytest.approx(raw * PICKUP_GAIN_KEPT, abs=0.002)


def test_worse_players_mean_stand_pat(data):
    result = suggest(data)
    assert result["free_agents"] == []
    assert "Stand pat" in result["advice"]


def test_small_gains_are_labelled(star_available, monkeypatch):
    monkeypatch.setattr("fantasy_basketball_mcp.pickups.WORTHWHILE_PICKUP_GAIN", 1.1)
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
