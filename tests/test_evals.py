"""The evals are only as good as their fake leagues and their scoring. Nothing here calls Claude."""

import asyncio
import json
import sys

import pytest

import claude_cli
import run
import serve
from fantasy_basketball_mcp import server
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
        assert "{" not in EVALS[name]["ask"].format(**build().names)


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
        EXAMPLE, "Score?", "You lead.", [ToolCall("get_matchup", {}, "554")], {"get_matchup": "Score"}
    )
    assert all(
        part in prompt for part in ("554", "You lead.", "0. [must] Gives the score", "1. [never] Brags")
    )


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
    assert (reply.text, reply.cost) == ("You lead.", 0.02)
    assert reply.calls == (ToolCall("get_matchup", {"team_id": 2}, "554"),)
    with pytest.raises(claude_cli.ClaudeError, match="not logged in"):
        claude_cli.read_events("", "not logged in", 1)


def outcome(name, passed, holdout=False, error=None):
    checks = () if error else (Check("must", "Gives the score", passed, "it did not"),)
    return run.Outcome(name, 1, holdout, "?", "", (), checks, 0.01, error)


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
    assert "punt" not in tools["suggest_pickups"]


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
    assert claude_cli.ask(["hi", "bye"], "model", "system").text == "1: bye"
