"""What to do in close weeks and lopsided ones."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from espn_api.basketball.constant import PRO_TEAM_MAP

from conftest import NOW, YEAR, league_settings, make_player, raw_teams, tipoff_ms
from fantasy_basketball_mcp.analysis import forecast_matchup
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.constants import WORTHWHILE_PICKUP_GAIN
from fantasy_basketball_mcp.espn import build_league_data
from fantasy_basketball_mcp.gameplan import _describe_plan
from fantasy_basketball_mcp.pickups import _advice, _lopsided_advice, suggest_pickups
from fantasy_basketball_mcp.simulation import MatchupOdds
from fantasy_basketball_mcp.strategy import category_groups, classify, explain, recommend

NEXT_WEEK_TEAM = 3  # an NBA team that is off this week and plays every day of the next one


@pytest.mark.parametrize(
    ("chance", "situation"),
    [(0.95, "safe_win"), (0.75, "favored"), (0.5, "tight"), (0.25, "underdog"), (0.05, "long_shot")],
)
def test_situations(chance, situation):
    assert classify(chance) == situation


@pytest.mark.parametrize(
    ("chance", "best_case", "may_punt", "each_category", "expected"),
    [
        (0.5, 0.6, True, False, "push"),
        (0.9, None, True, False, "protect_and_stash"),
        (0.1, None, True, False, "swing_or_punt"),  # not worked out yet
        (0.1, 0.2, True, False, "swing"),  # the adds can make it a contest
        (0.05, 0.08, True, False, "punt"),
        (0.145, 0.155, True, False, "punt"),  # past the line, but by too little to matter
        (0.05, 0.08, False, False, "swing"),  # a playoff loss ends the season
        (0.05, 0.08, True, True, "push"),  # every category counts in the standings
        (0.95, None, True, True, "push"),
    ],
)
def test_recommendations(chance, best_case, may_punt, each_category, expected):
    assert recommend(chance, best_case, may_punt, each_category) == expected


@pytest.mark.parametrize(("share", "shown"), [(1.0, "over 99%"), (0.0, "under 1%"), (0.9, "90%")])
def test_no_unfinished_week_is_called_certain(share, shown):
    assert f" at {shown}" in explain("push", share)


def test_category_groups():
    chances = {"PTS": 0.95, "REB": 0.6, "AST": 0.5, "STL": 0.3, "TO": 0.02}
    groups = category_groups(MatchupOdds(0.5, 0, 2.5, chances, dict.fromkeys(chances, 0.0)), list(chances))
    assert groups == {
        "likely_won": ["PTS"],
        "in_play": ["REB", "AST", "STL"],
        "likely_lost": ["TO"],
        "needed_to_win": 3,
        "easiest_path_to_win": ["PTS", "REB", "AST"],
    }


# --- in a league -------------------------------------------------------------


def build(league, used=1, **settings):
    for key, value in settings.items():
        setattr(league.settings, key, value)
    data = build_league_data(
        league, Config(league_id=1, year=YEAR, team_id=1), league_settings(), raw_teams(used)
    )
    return replace(data, waivers={})


def suggest(data, limit=3):
    return suggest_pickups(data, data.league.teams[0], None, (), None, limit, NOW)


def score(league, mine, theirs):
    """Multiply each team's score so far; turnovers go the other way."""

    def scaled(by):
        return {
            k: v / by if k == "TO" else v if k.endswith("%") else v * by for k, v in league.banked.items()
        }

    league.live = {1: scaled(mine), 2: scaled(theirs)}


@pytest.fixture
def next_week_star(league):
    league.pro_schedule[NEXT_WEEK_TEAM] = {str(d): [{"date": tipoff_ms(d)}] for d in range(63, 70)}
    league.agents[0] = make_player(
        900, "Next Week Star", scale=2.0, slot="", team=PRO_TEAM_MAP[NEXT_WEEK_TEAM]
    )
    return league


def test_a_safe_win_stashes_for_next_week(next_week_star):
    score(next_week_star, 8, 1)
    # Someone with no games left this week can go without costing anything.
    next_week_star.teams[0].roster[3].proTeam = "NYK"
    strategy = suggest(build(next_week_star))["strategy"]
    assert (strategy["situation"], strategy["recommendation"]) == ("safe_win", "protect_and_stash")
    assert strategy["plan"] is None
    stash = strategy["stashes"][0]
    assert stash["add"] == "Next Week Star"
    assert stash["helps_matchup"] == 10
    assert stash["games_by_matchup"] == {9: 0, 10: 7, 11: 0}
    assert stash["worth_a_move"]
    assert stash["change_this_matchup"] >= -0.02


def test_a_hopeless_week_is_punted_for_next_week(next_week_star):
    score(next_week_star, 1, 8)
    result = suggest(build(next_week_star))
    strategy = result["strategy"]
    assert (strategy["situation"], strategy["recommendation"]) == ("long_shot", "punt")
    assert strategy["stashes"][0]["add"] == "Next Week Star"
    assert "punt week" in result["advice"]


def test_a_playoff_week_is_never_punted(next_week_star):
    score(next_week_star, 1, 8)
    strategy = suggest(build(next_week_star, reg_season_count=8))["strategy"]
    assert strategy["recommendation"] == "swing"
    assert strategy["stashes"] == []
    assert "playoff" in strategy["why"]


def test_no_week_is_punted_where_every_category_counts(next_week_star):
    score(next_week_star, 1, 8)
    strategy = suggest(build(next_week_star, scoring_type="H2H_CATEGORY"))["strategy"]
    assert strategy["recommendation"] == "push"


def advice_for(strategy, free=()):
    return _advice(free, (), any(p.worth_a_move for p in free), True, strategy)


def test_small_moves_that_add_up_are_offered_but_not_urged():
    small = SimpleNamespace(worth_a_move=False)
    plan = {"worth_making": False, "moves": [{}, {}], "win_chance_now": 0.457, "win_chance_after": 0.483}
    offered = advice_for({"plan": {**plan, "optional": True}}, [small])
    assert offered.startswith("Standing pat is fine")
    assert "46% to 48%" in offered and "optional" in offered
    assert "strategy.plan" not in advice_for({"plan": plan}, [small])


@pytest.mark.parametrize(
    ("first", "total", "all_in", "worth_making", "optional"),
    [
        (0.05, 0.07, False, False, True),  # only adds up together
        (0.07, 0.09, False, True, False),  # one is enough on its own
        (0.03, 0.05, False, False, False),  # too small even together
        (0.05, 0.07, True, True, False),  # a long shot has nothing to lose
    ],
)
def test_a_plan_is_firm_only_if_one_move_is_worth_it(data, first, total, all_in, worth_making, optional):
    def move(gain, after):
        return SimpleNamespace(
            add=SimpleNamespace(name="New", can_play=lambda _: True), drop=None,
            worth_a_move=gain >= WORTHWHILE_PICKUP_GAIN, after=SimpleNamespace(win_share=0.4 + after),
        )  # fmt: skip

    moves = [move(first, first), move(total - first, total)]
    plan = _describe_plan(data, SimpleNamespace(periods=()), moves, lambda _: 0.0, 0.4, 0.42, all_in)
    assert (plan["worth_making"], "optional" in plan) == (worth_making, optional)


@pytest.mark.parametrize(("season", "mentioned"), [(0.02, True), (-0.02, False)])
def test_a_small_upgrade_is_offered_only_if_it_lasts(season, mentioned):
    stash = {
        "add": "New Guy", "drop": "Old Guy", "worth_a_move": False, "if_kept_all_season": season,
        "realistic_gain": 0.02, "change_this_matchup": -0.01, "helps_matchup": 10,
    }  # fmt: skip
    advice = _lopsided_advice(
        {"recommendation": "protect_and_stash", "why": "", "stashes": [stash], "plan": None}, True
    )
    assert "standing pat is fine" in advice
    assert ("New Guy" in advice) == mentioned


def test_without_adds_there_is_no_plan_or_stash(next_week_star):
    score(next_week_star, 1, 8)
    result = suggest(build(next_week_star, used=4))
    assert "No adds left" in result["advice"]
    assert result["strategy"]["plan"] is None
    assert result["strategy"]["stashes"] == []


def test_a_close_week_gets_one_plan_for_all_adds(league):
    for i in range(3):
        league.agents[i] = make_player(900 + i, f"Star {i}", scale=2.0 - 0.1 * i, slot="")
    result = suggest(build(league, used=2))
    strategy = result["strategy"]
    assert strategy["recommendation"] == "push"
    plan = strategy["plan"]
    assert len(plan["moves"]) == result["moves"]["left_this_matchup"] == 2
    assert len({m["add"] for m in plan["moves"]}) == len({m["drop"] for m in plan["moves"]}) == 2
    assert plan["win_chance_after"] > plan["win_chance_now"]
    assert plan["worth_making"]
    assert all(m["if_kept_all_season"] is not None for m in plan["moves"])
    assert plan["moves"][0]["add"] == result["free_agents"][0]["add"]["name"]


def test_a_plan_never_drops_someone_it_just_added(league):
    for i in range(6):
        league.agents[i] = make_player(900 + i, f"Star {i}", scale=1.5, slot="")
    moves = suggest(build(league, used=0))["strategy"]["plan"]["moves"]
    assert not {m["add"] for m in moves} & {m["drop"] for m in moves}


def test_no_useful_adds_means_no_plan(league):
    strategy = suggest(build(league))["strategy"]
    assert strategy["plan"] is None


def test_the_forecast_says_what_kind_of_week_it_is(league):
    score(league, 1, 8)
    data = build(league)
    result = forecast_matchup(data, data.league.teams[0], None, "blend", None, NOW)
    assert result["strategy"]["recommendation"] == "swing_or_punt"
    assert "PTS" in result["strategy"]["categories"]["likely_lost"]
    assert result["moves"]["left_this_matchup"] == 3


def test_stashing_needs_a_next_matchup(next_week_star):
    score(next_week_star, 8, 1)
    data = build(next_week_star)
    weeks = {k: v for k, v in data.calendar.matchup_weeks.items() if k <= 9}
    data = replace(data, calendar=replace(data.calendar, matchup_weeks=weeks))
    assert suggest(data)["strategy"]["stashes"] == []
