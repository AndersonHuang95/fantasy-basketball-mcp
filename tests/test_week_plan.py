"""A dated schedule of pickups. The fake league's matchup has three days left: Friday 18 to Sunday 20 December."""

import datetime as dt
from dataclasses import replace

import pytest
from espn_api.basketball.constant import PRO_TEAM_MAP

from conftest import NOW, YEAR, league_settings, make_player, raw_teams, tipoff_ms
from fantasy_basketball_mcp import week_plan
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.constants import PICKUP_GAIN_KEPT
from fantasy_basketball_mcp.espn import build_league_data
from fantasy_basketball_mcp.season import NBA_TIMEZONE
from fantasy_basketball_mcp.waivers import Waiver
from fantasy_basketball_mcp.week_plan import plan_week, planned_players

FRIDAY, SATURDAY, SUNDAY = 60, 61, 62
AFTER_TIP_OFF = NOW.replace(hour=20)


@pytest.fixture(autouse=True)
def any_week_counts_as_close(monkeypatch):
    """The fake teams are lopsided once a star joins, so only the tests about that use the real rule."""
    monkeypatch.setattr("fantasy_basketball_mcp.strategy.BLOWOUT_CHANCE", 1.01)


def agent(league, number, name, days, scale=1.6):
    """A free agent whose NBA team plays only on ``days``."""
    team = 3 + number
    league.pro_schedule[team] = {str(d): [{"date": tipoff_ms(d)}] for d in days}
    league.agents[number] = make_player(900 + number, name, scale=scale, slot="", team=PRO_TEAM_MAP[team])


def build(league, used=1):
    league.player_map |= {p.name: p.playerId for p in league.agents}
    config = Config(league_id=1, year=YEAR, team_id=1)
    return replace(build_league_data(league, config, league_settings(), raw_teams(used)), waivers={})


@pytest.fixture
def streamers(league):
    """Two players with games on different days, and only one spot worth giving up."""
    agent(league, 0, "Saturday Star", [SATURDAY])
    agent(league, 1, "Sunday Star", [SUNDAY])
    return league


KEEP = ["Player 100", "Player 101", "Player 102"]


def plan(data, now=NOW, **kwargs):
    return plan_week(data, data.league.teams[0], now=now, **kwargs)


def test_one_spot_goes_to_a_new_player_as_soon_as_the_last_one_is_done(streamers):
    schedule = plan(build(streamers), keep=KEEP)["schedules"]["one_spot"]
    first, second = schedule["moves"]
    assert (first["add"], first["drop"]) == ("Saturday Star", "Player 103")
    assert (second["add"], second["drop"]) == ("Sunday Star", "Saturday Star")
    assert first["games_for_you"] == ["Sat 2026-12-19"]
    assert second["make_from"] == "Sun 2026-12-20"
    assert second["make_before"] == "Sun Dec 20, 07:00 PM ET"
    assert schedule["players_lost"] == ["Player 103"]


def test_a_move_waits_until_the_player_dropped_has_played(streamers):
    """Player 103 plays Friday, so he goes on Saturday."""
    first = plan(build(streamers), keep=KEEP)["schedules"]["one_spot"]["moves"][0]
    assert first["make_from"] == "Sat 2026-12-19"
    assert not first["can_do_today"]


def test_a_player_with_no_game_first_can_be_replaced_today(streamers):
    agent(streamers, 2, "unused", [])
    idle = streamers.teams[0].roster[3]
    idle.proTeam = PRO_TEAM_MAP[5]  # no games at all this week
    streamers.pro_schedule[5] = {"70": [{"date": tipoff_ms(70)}]}
    result = plan(build(streamers), keep=KEEP)
    first = result["schedules"]["one_spot"]["moves"][0]
    assert (first["make_from"], first["can_do_today"]) == ("Fri 2026-12-18", True)
    assert first["games_for_you"] == ["Sat 2026-12-19"]


def test_nothing_starts_today_once_games_have_begun(league):
    agent(league, 0, "Every Day", [FRIDAY, SATURDAY, SUNDAY])
    move = plan(build(league), AFTER_TIP_OFF)["schedules"]["any_day"]["moves"][0]
    assert move["make_from"] == "Sat 2026-12-19"
    assert "Fri 2026-12-18" not in move["games_for_you"]


def test_gains_are_cut_like_other_pickups(streamers, monkeypatch):
    shown = plan(build(streamers), keep=KEEP)["schedules"]["one_spot"]
    monkeypatch.setattr(week_plan, "PICKUP_GAIN_KEPT", 1.0)
    raw = plan(build(streamers), keep=KEEP)["schedules"]["one_spot"]
    assert shown["realistic_gain"] == pytest.approx(raw["realistic_gain"] * PICKUP_GAIN_KEPT, abs=0.001)
    assert shown["win_chance_after"] == pytest.approx(
        shown["win_chance_now"] + shown["realistic_gain"], abs=0.002
    )


def test_it_never_plans_more_adds_than_are_left(streamers):
    schedules = plan(build(streamers, used=3), keep=KEEP)["schedules"]
    assert max(len(s["moves"]) for s in schedules.values()) == 1


def test_no_adds_left_means_no_schedule(streamers):
    result = plan(build(streamers, used=4))
    assert result["schedules"] == {}
    assert result["advice"].startswith("No adds left in this matchup")
    assert "players below" not in result["advice"]


def test_each_add_has_a_backup_who_plays_on_the_same_days(streamers):
    agent(streamers, 2, "Second Sunday Star", [SUNDAY], scale=1.5)
    moves = plan(build(streamers), keep=KEEP)["schedules"]["one_spot"]["moves"]
    backups = {m["add"]: m["backup"] for m in moves}
    assert backups == {"Saturday Star": None, "Sunday Star": "Second Sunday Star"}


def test_no_two_moves_share_a_backup(league):
    agent(league, 0, "First", [SATURDAY], scale=1.8)
    agent(league, 1, "Second", [SATURDAY], scale=1.7)
    agent(league, 2, "Third", [SATURDAY], scale=1.6)
    moves = plan(build(league))["schedules"]["any_day"]["moves"]
    backups = [m["backup"] for m in moves if m["backup"]]
    assert len(moves) >= 2
    assert backups and len(backups) == len(set(backups))


def test_a_taken_player_can_be_avoided(streamers):
    result = plan(build(streamers), keep=KEEP, avoid=["Sunday Star"])
    assert result["avoided"] == ["Sunday Star"]
    assert "Sunday Star" not in planned_players(result)
    with pytest.raises(ValueError, match="Not an available player"):
        plan(build(streamers), avoid=["Nobody"])


def test_players_on_waivers_are_left_out(streamers):
    clears = Waiver(dt.datetime(2026, 12, 19, 3, tzinfo=NBA_TIMEZONE))
    data = replace(build(streamers), waivers={900: clears})
    assert "Saturday Star" not in planned_players(plan(data, keep=KEEP))


def test_keeping_everyone_leaves_nothing_to_do(streamers):
    result = plan(build(streamers), keep=[*KEEP, "Player 103"])
    assert (result["recommended"], result["schedules"]) == (None, {})
    assert "keep list" in result["advice"]


def test_worse_players_mean_hold(data):
    result = plan(replace(data, waivers={}))
    assert (result["recommended"], result["schedules"]) == (None, {})
    assert result["advice"].startswith("Hold")


def test_a_lopsided_week_is_sent_to_the_existing_advice(streamers, monkeypatch):
    monkeypatch.setattr("fantasy_basketball_mcp.strategy.BLOWOUT_CHANCE", 0.5)
    result = plan(build(streamers))
    assert result["schedules"] == {}
    assert "suggest_pickups" in result["advice"]


def test_too_late_on_the_last_night(streamers):
    streamers.scoringPeriodId = SUNDAY
    result = plan(build(streamers), dt.datetime(2026, 12, 20, 21, tzinfo=NBA_TIMEZONE))
    assert result["advice"].startswith("Too late for this matchup")


def test_next_week_says_when_its_moves_count(league):
    agent(league, 0, "Next Week Star", range(63, 70))
    result = plan(build(league), matchup_period=10)
    assert result["matchup_period"] == 10
    assert "Matchup 10 starts 2026-12-21" in result["timing"]
    move = result["schedules"]["any_day"]["moves"][0]
    assert (move["make_from"], move["can_do_today"]) == ("Mon 2026-12-21", False)
    assert "less certain" not in result["basis"]


def test_a_week_already_under_way_is_less_certain(streamers):
    assert "less certain" in plan(build(streamers), keep=KEEP)["basis"]


def option(gain, worth=True, lost=1, later=0.0):
    move = {"add": "A", "drop": "B", "backup": None, "can_do_today": True}
    return {
        "realistic_gain": gain,
        "worth_making": worth,
        "players_lost": ["B"] * lost,
        "moves": [move],
        "if_never_undone": later,
        "later_weeks_lose_more": -later > gain,
    }


@pytest.mark.parametrize(
    ("any_day", "one_spot", "expected"),
    [
        (option(0.08), option(0.05), "any_day"),
        (option(0.05), option(0.045), "one_spot"),  # a coin flip, so give up fewer players
        (option(0.04, worth=False), option(0.03), "one_spot"),
        (option(0.04, worth=False), option(0.02, worth=False), None),
        (option(0.08), None, "any_day"),
        (option(0.06, later=-0.1), option(0.04), "one_spot"),
        (option(0.06, later=-0.1), None, "any_day"),  # with a warning
        (option(0.06, later=-0.1), option(0.04, later=-0.05), "any_day"),
        (None, None, None),
    ],
)
def test_which_schedule_is_recommended(any_day, one_spot, expected):
    schedules = {k: v for k, v in (("any_day", any_day), ("one_spot", one_spot)) if v}
    assert week_plan._recommend(schedules, must_win=False) == expected


def test_the_advice_offers_the_way_that_gives_up_fewer_players():
    schedules = {"any_day": option(0.08, lost=3), "one_spot": option(0.05)}
    advice = week_plan._advice("any_day", schedules, must_win=False)
    assert "Make today: add A." in advice
    assert "one_spot gains 5 points instead of 8 points, but gives up 1 player(s) instead of 3" in advice


def test_a_schedule_that_costs_more_later_comes_with_a_warning():
    schedules = {"any_day": option(0.06, later=-0.1), "one_spot": option(0.04)}
    cost = "worth 10 points in every later week"
    assert f"any_day would gain 6 points this week, but drops players who are {cost}" in week_plan._advice(
        "one_spot", schedules, must_win=False
    )
    alone = week_plan._advice("any_day", {"any_day": schedules["any_day"]}, must_win=False)
    assert "The catch: it drops" in alone and cost in alone


def test_a_playoff_week_is_worth_any_later_cost():
    schedules = {"any_day": option(0.06, later=-0.1), "one_spot": option(0.04)}
    assert week_plan._recommend(schedules, must_win=True) == "any_day"
    assert "later week" not in week_plan._advice("any_day", schedules, must_win=True)


def test_a_near_tie_says_why_one_spot_wins():
    schedules = {"any_day": option(0.05, lost=3), "one_spot": option(0.045)}
    advice = week_plan._advice("one_spot", schedules, must_win=False)
    assert "too close to matter, and gives up 3 players instead of 1" in advice


@pytest.mark.parametrize(("day_one_gain", "worth_making"), [(0.07, True), (0.05, False)])
def test_a_small_schedule_counts_only_if_suggest_pickups_would_agree(
    streamers, monkeypatch, day_one_gain, worth_making
):
    real = week_plan.add_moves

    def fixed(begin, candidates, forecast, way, *rest):
        return real(begin, candidates, forecast, way, *rest)[0], day_one_gain if way == "day_one" else 0.08

    monkeypatch.setattr(week_plan, "add_moves", fixed)
    assert plan(build(streamers), keep=KEEP)["schedules"]["any_day"]["worth_making"] == worth_making


def test_more_turnovers_are_listed_as_worse(streamers):
    words = plan(build(streamers), keep=KEEP)["schedules"]["one_spot"]["in_words"]
    assert "PTS" in words["better_odds_in"]
    assert "TO" in words["worse_odds_in"]
