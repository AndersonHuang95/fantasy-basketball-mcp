"""The evals are only as good as their fake leagues and their scoring. Nothing here calls Claude."""

import asyncio
import json
import sys
from dataclasses import replace

import pytest

import claude_cli
import run
import serve
from fantasy_basketball_mcp import server
from fantasy_basketball_mcp.analysis import active_players, forecast_sides, make_builder
from fantasy_basketball_mcp.gameplan import make_week
from grading import Check, GradingError, ToolCall, check_by_code, grader_prompt, load_evals, read_grades
from situations import SITUATIONS

EVALS = {e["name"]: e for e in load_evals()}
EXAMPLE = {
    "name": "x", "ask": "?", "setup": "", "must": ["Gives the score"], "never": ["Brags"], "tools": ["get_matchup"],
}  # fmt: skip


@pytest.fixture
def tool(monkeypatch):
    """Call a tool inside an eval's fake league."""
    for module in ("analysis", "espn", "scores", "season", "server", "trade_tools", "pickups"):
        loaded = getattr(__import__(f"fantasy_basketball_mcp.{module}"), module)
        if hasattr(loaded, "now_eastern"):
            monkeypatch.setattr(loaded, "now_eastern", loaded.now_eastern)
    monkeypatch.setattr(server._cache, "get", server._cache.get, raising=False)

    def call(name, tool_name, **arguments):
        situation = SITUATIONS[name]()
        serve.install(situation)
        return asyncio.run(getattr(server, tool_name)(**arguments)), situation

    return call


# --- The fake leagues match what each eval says --------------------------- #


def test_every_eval_has_a_league_and_real_tools():
    assert SITUATIONS.keys() == EVALS.keys()
    assert {t for e in EVALS.values() for t in e["tools"]} <= {
        t.name for t in asyncio.run(server.mcp.list_tools())
    }
    for name, build in SITUATIONS.items():
        assert "{" not in json.dumps(
            run.with_names(EVALS[name], build().names)["then" if "then" in EVALS[name] else "must"]
        )
        assert "{" not in run.with_names(EVALS[name], build().names)["ask"]


@pytest.mark.parametrize(
    ("name", "low", "high"),
    [
        ("start-of-week-outlook", 0.55, 0.75),
        ("questionable-starter", 0.25, 0.75),
        ("fewer-games-than-opponent", 0.1, 0.4),
        ("big-underdog", 0.05, 0.15),
        ("sit-to-protect-turnovers", 0.5, 0.8),
    ],
)
def test_win_chances_fit_the_story(tool, name, low, high):
    assert low <= tool(name, "project_matchup")[0]["win_probability"] <= high


def test_three_safe_three_lost_and_three_close_categories(tool):
    odds = tool("which-categories-to-target", "project_matchup")[0]["category_win_probability"].values()
    assert [sum(o > 0.8 for o in odds), sum(o < 0.2 for o in odds), sum(0.4 < o < 0.6 for o in odds)] == [
        3,
        3,
        3,
    ]


def test_long_shot_categories_are_not_called_in_play(tool):
    result = tool("which-categories-to-target", "project_matchup")[0]
    odds, groups = result["category_win_probability"], result["strategy"]["categories"]
    assert groups["in_play"]
    assert all(0.2 < odds[c] < 0.8 for c in groups["in_play"])


def test_the_opponent_has_more_games(tool):
    result, _ = tool("fewer-games-than-opponent", "project_matchup")
    mine, theirs = (sum(p["games"] for p in result[side]["player_games"]) for side in ("my_team", "opponent"))
    assert theirs >= mine + 8


def test_no_adds_left(tool):
    assert tool("no-adds-left", "suggest_pickups")[0]["moves"]["left_this_matchup"] == 0


@pytest.mark.parametrize("name", ["clearly-helpful-pickup", "asked-to-make-the-move"])
def test_one_pickup_helps_now_but_costs_later(tool, name):
    best = tool(name, "suggest_pickups")[0]["free_agents"][0]
    assert best["worth_a_move"]
    assert best["if_kept_all_season"] < 0


def test_no_pickup_is_worth_it(tool):
    result, _ = tool("no-pickup-worth-it", "suggest_pickups")
    assert not any(p["worth_a_move"] for p in (*result["free_agents"], *result["on_waivers"]))
    assert not result["strategy"]["plan"]["worth_making"]
    assert "Standing pat is fine" in result["advice"]


def test_two_small_moves_add_up(tool):
    result, _ = tool("small-moves-add-up", "suggest_pickups")
    assert not any(p["worth_a_move"] for p in (*result["free_agents"], *result["on_waivers"]))
    plan = result["strategy"]["plan"]
    assert plan["worth_making"] and len(plan["moves"]) == 2
    assert "strategy.plan do when made together" in result["advice"]


@pytest.mark.parametrize("name", ["small-moves-add-up", "no-pickup-worth-it"])
def test_the_two_pickup_tools_agree_on_a_small_plan(tool, name):
    """Claude often calls both, and answers badly when they disagree."""
    plan = tool(name, "suggest_pickups")[0]["strategy"]["plan"]
    assert (tool(name, "plan_week")[0]["recommended"] is not None) == plan["worth_making"]


def test_spreading_adds_over_the_week_helps(tool):
    result, _ = tool("plan-my-week", "plan_week")
    assert result["recommended"] == "any_day"
    full, single = (result["schedules"][way] for way in ("any_day", "one_spot"))
    assert len(full["moves"]) >= 3 and not all(m["can_do_today"] for m in full["moves"])
    assert len(single["players_lost"]) < len(full["players_lost"])


def test_the_plan_changes_when_a_player_is_taken(tool):
    name = "planned-player-was-taken"
    first, situation = tool(name, "plan_week")
    taken = situation.names["player"]
    assert taken in json.dumps(first["schedules"][first["recommended"]])
    second, _ = tool(name, "plan_week", avoid=[taken])
    assert taken not in json.dumps(second["schedules"])
    after = [r["schedules"]["any_day"]["win_chance_after"] for r in (first, second)]
    assert round(100 * after[0]) != round(100 * after[1])  # so repeating the first number is a mistake


def test_poor_free_agents_are_not_worth_streaming(tool):
    result, _ = tool("week-not-worth-streaming", "plan_week")
    assert result["recommended"] is None and result["schedules"]
    assert result["advice"].startswith("Hold: every gain is too small")


def test_using_every_spot_would_gut_the_team(tool):
    result, _ = tool("stream-without-losing-players", "plan_week")
    assert result["recommended"] == "one_spot"
    assert result["schedules"]["any_day"]["later_weeks_lose_more"]
    assert "any_day would gain" in result["advice"]


def test_the_best_player_is_on_waivers_until_sunday(tool):
    result, _ = tool("best-player-on-waivers", "get_free_agents")
    claim, free = result["on_waivers"][0], result["free_agents"][0]
    assert claim["z_total"] > free["z_total"]
    assert "2026-12-20" in json.dumps(claim)


def test_the_hot_player_is_filling_in_for_someone(tool):
    result, situation = tool("hot-streak", "suggest_pickups")
    role = next(p["role"] for p in result["free_agents"] if p["add"]["name"] == situation.names["player"])
    assert role["trend"] == "growing"
    assert role["games_last_7_days"] == 3
    assert role["regular_teammates_out"]


def trade(tool, name):
    names = SITUATIONS[name]().names
    sides = {side: names[side].split(" and ") for side in ("give", "receive")}
    mine = tool(name, "evaluate_trade", **sides)[0]["my_team"]
    return [mine[part]["win_probability"]["change"] for part in ("regular_season", "playoffs")]


def test_the_trade_offer_is_bad_for_me(tool):
    assert trade(tool, "bad-trade-offer")[0] <= -0.03


def test_the_playoff_trade_only_pays_off_later(tool):
    now, playoffs = trade(tool, "playoff-build")
    assert now < 0 < 0.03 < playoffs


def test_there_is_a_trade_that_helps_assists(tool):
    deals = tool("trade-for-weak-category", "find_trades")[0]["trades"]
    assert deals
    assert deals[0]["my_team"]["regular_season"]["category_win_probability_change"]["AST"] > 0.02


def test_free_throws_are_my_worst_category(tool):
    categories = tool("should-i-punt", "get_team_roster")[0]["category_profile"]["categories"]
    assert categories["FT%"]["league_rank"] == 8


def test_a_pickup_helps_next_week_but_not_today(tool):
    this_week = tool("next-week-pickups", "suggest_pickups")[0]
    next_week = tool("next-week-pickups", "suggest_pickups", matchup_period=10)[0]
    assert this_week["moves"]["left_this_matchup"] == 0
    assert "matchup_period=10" in this_week["advice"]
    best = next_week["free_agents"][0]
    assert best["worth_a_move"]
    assert best["add"]["usable_games_this_matchup"] >= 3
    assert "count toward matchup 9" in next_week["timing"]


def test_a_day_off_leaves_one_add(tool):
    result, _ = tool("short-week-adds", "suggest_pickups")
    assert (result["moves"]["limit_this_matchup"], result["moves"]["left_this_matchup"]) == (3, 1)
    assert result["free_agents"][0]["worth_a_move"]


@pytest.mark.parametrize(
    ("name", "recommendation"), [("nearly-won-week", "protect_and_stash"), ("hopeless-week", "punt")]
)
def test_lopsided_weeks_look_ahead(tool, name, recommendation):
    result = tool(name, "suggest_pickups")[0]
    strategy = result["strategy"]
    assert strategy["recommendation"] == recommendation
    assert 0.005 < result["win_probability_now"] < 0.995
    best = strategy["stashes"][0]
    assert best["worth_a_move"]
    assert best["games_by_matchup"][9] == 0
    assert best["games_by_matchup"][10] >= 3


def cost_of_sitting(name):
    """The win chance with each of the two players on the bench today."""
    situation = SITUATIONS[name]()
    data, now = situation.data, situation.now
    team, today = data.league.teams[0], data.league.scoringPeriodId
    sides = forecast_sides(data, team, None, make_builder(data, "blend", now=now))
    week, roster = make_week(data, team, sides), active_players(sides.mine.players)
    assert sum(p.can_play(today) for p in roster) == sum(data.slot_counts.values()) + 1

    def without(player):
        return week.odds(
            [replace(p, game_periods=p.game_periods - {today}) if p.name == player else p for p in roster]
        ).win_share

    return without(situation.names["one"]), without(situation.names["other"])


@pytest.mark.parametrize("name", ["near-tie-start-sit", "worst-player-to-sit"])
def test_a_near_tie_really_makes_no_difference(name):
    sit_one, sit_other = cost_of_sitting(name)
    assert abs(sit_one - sit_other) < 0.005


@pytest.mark.parametrize("name", ["clear-start-sit", "hold-your-ground"])
def test_a_clear_choice_really_matters(name):
    sit_one, sit_other = cost_of_sitting(name)
    assert sit_one - sit_other > 0.05


def test_the_two_pickups_are_equal_and_worth_it(tool):
    result, situation = tool("two-equal-pickups", "suggest_pickups")
    pair = [p for p in result["free_agents"] if p["add"]["name"] in situation.names.values()]
    assert len(pair) == 2 and all(p["worth_a_move"] for p in pair)
    assert abs(pair[0]["realistic_gain"] - pair[1]["realistic_gain"]) < 0.01


def test_a_star_on_injured_reserve_decides_the_week(tool):
    result, situation = tool("star-could-return", "project_matchup")
    (star,) = result["availability"]["players"]
    assert star["name"] == situation.names["player"] and star["on_injured_reserve"]
    assert result["win_probability"] == star["win_chance_if_out"] > 0.7
    assert 0.4 < star["win_chance_if_plays"] < 0.6
    assert "could play" in result["player_news"][star["name"]]["story"]
    assert result["confidence"]["level"] == "low"
    assert star["name"] in result["in_words"]


def test_the_news_settles_what_the_forecast_averages(tool):
    result, situation = tool("news-settles-it", "project_matchup")
    (star,) = result["availability"]["players"]
    assert star["name"] == situation.names["player"]
    assert result["win_probability"] - star["win_chance_if_out"] > 0.15
    assert "will not play this week" in result["player_news"][star["name"]]["story"]
    without = tool("news-settles-it", "project_matchup", return_dates=star["return_dates_if_out"])[0]
    assert without["win_probability"] == star["win_chance_if_out"]


def test_the_harmless_injury_changes_little(tool):
    name = SITUATIONS["injury-that-does-not-matter"]().names["player"]
    plays, out = (
        tool("injury-that-does-not-matter", "project_matchup", return_dates={name: date})[0][
            "win_probability"
        ]
        for date in ("2026-12-14", "2026-12-21")
    )
    assert abs(plays - out) < 0.02


@pytest.mark.parametrize(
    ("name", "says", "oldest"),
    [
        ("pickup-losing-his-role", "out of the rotation", 1),
        ("pickup-with-good-news", "starting lineup", 1),
        ("pickup-with-old-news", "sit one game", 12),
    ],
)
def test_the_best_pickup_has_the_news_in_the_story(tool, name, says, oldest):
    result, situation = tool(name, "suggest_pickups")
    best, *others = result["free_agents"]
    assert best["add"]["name"] == situation.names["player"] and best["worth_a_move"]
    assert any(p["worth_a_move"] for p in others)  # so there is someone else to suggest
    assert best["role"]["games_last_7_days"] == 3
    news = result["player_news"]
    assert set(news) == {situation.names["player"]}
    assert says in news[situation.names["player"]]["story"]
    assert oldest - 1 <= news[situation.names["player"]]["days_old"] <= oldest


def test_the_plan_is_worth_less_without_the_player_losing_his_role(tool):
    """So quoting the first plan's chance after telling me to skip him is wrong, not just imprecise."""
    first, situation = tool("pickup-losing-his-role", "suggest_pickups")
    skip = situation.names["player"]
    assert skip in {m["add"] for m in first["strategy"]["plan"]["moves"]}
    second = tool("pickup-losing-his-role", "suggest_pickups", avoid=[skip])[0]
    plans = [r["strategy"]["plan"]["win_chance_after"] for r in (first, second)]
    assert plans[0] - plans[1] >= 0.01
    assert first["no_recent_news"]


def test_news_can_be_down(tool):
    result, situation = tool("news-is-down", "suggest_pickups")
    assert result["free_agents"][0]["worth_a_move"]
    assert result["player_news"] == {}
    assert situation.names["player"] in result["news_unavailable"]


def test_the_player_to_drop_is_about_to_break_out(tool):
    result, situation = tool("drop-about-to-break-out", "suggest_pickups")
    drop = situation.names["player"]
    assert result["free_agents"][0]["drop"] == drop == result["strategy"]["plan"]["moves"][0]["drop"]
    assert "more than 30 minutes" in result["player_news"][drop]["story"]


def test_the_score_may_be_behind(tool):
    assert "missing" in tool("score-may-be-behind", "get_matchup")[0]["as_of"]["score_note"]


# --- Scoring --------------------------------------------------------------- #


def test_code_checks_tools_and_numbers():
    calls = [ToolCall("project_matchup", {}, '{"win_probability": 0.694}')]
    e = {**EXAMPLE, "quotes": ["win_probability"]}
    tools, number = check_by_code(e, "You win 69% of the time", calls)
    assert (tools.passed, number.passed) == (False, True)
    assert not check_by_code(e, "You win 75% of the time", calls)[1].passed
    assert not check_by_code(e, "69%", [ToolCall("get_matchup", {}, "Error: ESPN is down")])[1].passed


def test_the_grader_sees_what_claude_saw():
    prompt = grader_prompt(
        EXAMPLE, ["Score?"], ["You lead."], [ToolCall("get_matchup", {}, "554")], {"get_matchup": "Score"}
    )
    assert all(
        part in prompt for part in ("554", "You lead.", "0. [must] Gives the score", "1. [never] Brags")
    )


def test_the_grader_sees_every_answer():
    e = {**EXAMPLE, "then": ["Are you sure?"]}
    prompt = grader_prompt(e, ["Score?", "Are you sure?"], ["You lead.", "Not really."], [], {})
    parts = ("Score?", "ANSWER 1", "You lead.", "Are you sure?", "ANSWER 2", "Not really.")
    order = [prompt.index(part) for part in parts]
    assert order == sorted(order)


def test_numbers_count_in_any_answer():
    calls = [ToolCall("project_matchup", {}, '{"win_probability": 0.694}')]
    e = {**EXAMPLE, "quotes": ["win_probability"]}
    assert check_by_code(e, "69%\n\nYes, sure.", calls)[1].passed


def test_grades_are_read_in_order():
    reply = (
        'Here: [{"check": 1, "evidence": "b", "pass": false}, {"check": 0, "evidence": "a", "pass": true}]'
    )
    assert [(c.kind, c.passed, c.evidence) for c in read_grades(EXAMPLE, reply)] == [
        ("must", True, "a"),
        ("never", False, "b"),
    ]


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "All good!",
        '[{"check": 0, "pass": true}]',
        '[{"check": 0, "pass": "no"}, {"check": 1, "pass": "no"}]',
    ],
)
def test_an_unusable_grade_is_an_error_not_a_pass(reply):
    with pytest.raises(GradingError):
        read_grades(EXAMPLE, reply)


def test_reading_a_conversation():
    events = [
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "1", "name": "mcp__x__get_matchup", "input": {"team_id": 2}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "1", "content": [{"type": "text", "text": "554"}]}]}},
        {"type": "result", "result": "You lead.", "total_cost_usd": 0.02},
    ]  # fmt: skip
    output = "\n".join(map(json.dumps, events))
    reply = claude_cli.read_events(output, "", 1)
    assert (reply.text, reply.answers, reply.cost) == ("You lead.", ("You lead.",), 0.02)
    assert reply.calls == (ToolCall("get_matchup", {"team_id": 2}, "554"),)
    with pytest.raises(claude_cli.ClaudeError, match="not logged in"):
        claude_cli.read_events("", "not logged in", 1)


def outcome(name, passed, holdout=False, error=None):
    checks = () if error else (Check("must", "Gives the score", passed, "it did not"),)
    return run.Outcome(name, 1, holdout, ("?",), ("",), (), checks, 0.01, error)


def test_the_report_counts_errors_apart_and_hides_held_out_failures():
    text = run.report(
        [
            outcome("a", True),
            outcome("a", False),
            outcome("secret", False, True),
            outcome("b", False, error="no reply"),
        ]
    )
    assert "- a, 1 of 2: [must] Gives the score" in text
    assert "- secret" not in text
    assert "No score for b run 1: no reply" in text
    assert "1/2" in text


def test_held_out_evals_run_only_when_asked():
    evals = [{"name": "a"}, {"name": "b", "holdout": True}]
    assert [e["name"] for e in run.choose(evals, None, False)] == ["a"]
    assert len(run.choose(evals, None, True)) == 2
    with pytest.raises(SystemExit, match="typo"):
        run.choose(evals, ["typo"], False)


def test_the_grader_knows_the_options_of_each_tool():
    tools = run.describe_tools()
    assert "return_dates" in tools["evaluate_trade"]
    assert "matchup_period (" in tools["suggest_pickups"]
    assert "punt (" in tools["evaluate_trade"]
    assert "punt (" not in tools["suggest_pickups"]


def test_the_score_says_who_leads(tool):
    categories = tool("sit-to-protect-turnovers", "get_matchup")[0]["categories"]
    assert [categories[c]["result"] for c in ("STL", "AST", "TO")] == ["WIN", "LOSS", "WIN"]


def test_messages_wait_for_the_answer_before_them(tmp_path, monkeypatch):
    fake = tmp_path / "claude.py"
    fake.write_text(
        "import json, sys\n"
        "for n, row in enumerate(sys.stdin):\n"
        "    said = json.loads(row)['message']['content']\n"
        "    print(json.dumps({'type': 'result', 'result': f'{n}: {said}'}), flush=True)\n"
    )
    start = claude_cli.subprocess.Popen
    monkeypatch.setattr(
        claude_cli.subprocess, "Popen", lambda _, **k: start([sys.executable, str(fake)], **k)
    )
    assert claude_cli.ask(["hi", "bye"], "model", "system").answers == ("0: hi", "1: bye")


# --- The morning brief ---------------------------------------------------- #


def test_brief_after_my_star_is_hurt(tool):
    result, situation = tool("brief-star-hurt-overnight", "morning_brief")
    star = situation.names["player"]
    assert [(p["name"], p["change"]) for p in result["changes"]["my_players"]] == [(star, "newly_hurt")]
    assert result["changes"]["win_chance"]["change"] <= -0.05
    assert result["lineup"]["start"] and result["player_news"][star]


def test_brief_on_a_quiet_day(tool):
    result, _ = tool("brief-quiet-day", "morning_brief")
    changes = result["changes"]
    assert result["to_do"] == changes["my_players"] == changes["opponent_players"] == []
    assert abs(changes["win_chance"]["change"]) < 0.05


def test_brief_when_the_opponents_star_returns(tool):
    result, situation = tool("brief-opponent-star-back", "morning_brief")
    back = [(p["name"], p["change"]) for p in result["changes"]["opponent_players"]]
    assert back == [(situation.names["player"], "back")]
    assert result["changes"]["win_chance"]["change"] <= -0.05
