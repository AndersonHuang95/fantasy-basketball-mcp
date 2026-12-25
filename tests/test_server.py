"""Tools as an MCP client sees them."""

import datetime as dt
import json
from importlib.metadata import version
from pathlib import Path

import pytest
import requests
from espn_api.requests.espn_requests import ESPNAccessDenied, ESPNInvalidLeague
from mcp.shared.memory import create_connected_server_and_client_session as connect

from conftest import YEAR, make_player, news_item, stat_line
from fantasy_basketball_mcp import espn, server
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.espn import LeagueCache, LeagueError, fetch_league
from fantasy_basketball_mcp.instructions import MAX_CHARS


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def cached(monkeypatch, data):
    monkeypatch.setattr(server._cache, "get", lambda: data)


async def call(tool, **arguments):
    async with connect(server.mcp._mcp_server) as client:
        result = await client.call_tool(tool, arguments)
        text = result.content[0].text
        return text if result.isError else json.loads(text)


@pytest.mark.anyio
async def test_no_tool_changes_the_league_and_all_are_documented():
    async with connect(server.mcp._mcp_server) as client:
        tools = (await client.list_tools()).tools
    assert {"project_matchup", "evaluate_trade", "get_team_roster"} <= {t.name for t in tools}
    assert all(t.description and not t.annotations.destructiveHint for t in tools)
    # The brief saves a small file on this computer, so it may not claim to be read-only.
    assert [t.name for t in tools if not t.annotations.readOnlyHint] == ["morning_brief"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "key"),
    [
        ("get_league_overview", {}, "starting_slots"),
        ("get_standings", {}, "standings"),
        ("get_team_roster", {"team_id": 2}, "category_profile"),
        ("get_matchup", {}, "categories"),
        ("project_matchup", {}, "win_probability"),
        ("get_free_agents", {"limit": 3}, "free_agents"),
        ("get_player", {"name": "player 100"}, "windows"),
        ("get_recent_activity", {}, "activity"),
        ("evaluate_trade", {"give": ["Player 103"], "receive": ["Player 200"]}, "verdict"),
        ("suggest_pickups", {}, "advice"),
        ("plan_week", {}, "advice"),
        ("compare_starters", {"players": ["Player 102", "Player 103"]}, "verdict"),
        ("evaluate_sitting", {}, "options"),
        ("find_trades", {"partner_team_id": 2}, "summary"),
        ("morning_brief", {}, "in_words"),
    ],
)
async def test_tools_return_data(tool, arguments, key):
    result = await call(tool, **arguments)
    assert isinstance(result, dict), result
    assert result[key]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "scored"),
    [
        ("get_league_overview", {}, False),
        ("get_standings", {}, False),
        ("get_team_roster", {}, False),
        ("get_matchup", {}, True),
        ("project_matchup", {}, True),
        ("get_free_agents", {}, False),
        ("get_player", {"name": "player 100"}, False),
        ("get_recent_activity", {}, False),
        ("evaluate_trade", {"give": ["Player 103"], "receive": ["Player 200"]}, False),
        ("suggest_pickups", {}, True),
        ("plan_week", {}, True),
        ("compare_starters", {"players": ["Player 102", "Player 103"]}, True),
        ("evaluate_sitting", {}, True),
        ("find_trades", {"partner_team_id": 2}, False),
        ("morning_brief", {}, True),
    ],
)
async def test_every_result_says_how_old_its_data_is(tool, arguments, scored):
    as_of = (await call(tool, **arguments))["as_of"]
    assert set(as_of) == ({"league", "score"} if scored else {"league"})
    assert all(dt.datetime.fromisoformat(t).tzinfo for t in as_of.values())


@pytest.mark.anyio
async def test_nothing_the_llm_is_told_gets_cut_off():
    """Claude Code drops whatever is past the limit, and does not warn the server."""
    assert len(server.mcp.instructions) <= MAX_CHARS
    for tool in await server.mcp.list_tools():
        assert len(tool.description) <= MAX_CHARS, tool.name


@pytest.mark.anyio
async def test_get_player_shows_recent_form(league):
    league.teams[0].roster[0].stats[f"{YEAR}_last_15"] = {"avg": stat_line(1.5), "total": {"GP": 6}}
    windows = (await call("get_player", name="Player 100"))["windows"]
    assert windows["last_15"]["per_game"]["MIN"] == 45


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("suggest_pickups", {}, {"Star Agent"}),
        ("plan_week", {}, {"Star Agent"}),
        ("compare_starters", {"players": ["Player 102", "Player 103"]}, {"Player 102", "Player 103"}),
        ("evaluate_trade", {"give": ["Player 103"], "receive": ["Player 200"]}, {"Player 103", "Player 200"}),
        ("project_matchup", {"matchup_period": 10}, {"Player 200"}),
    ],
)
async def test_recommended_players_come_with_news(league, tool, arguments, expected):
    league.agents[0] = make_player(900, "Star Agent", scale=2.0, slot="")
    league.player_map["Star Agent"] = 900
    league.teams[1].roster[0].injuryStatus = "DAY_TO_DAY"
    # Four starting spots for one position make a start/sit choice real.
    for player in league.teams[0].roster[:1]:
        player.eligibleSlots = ["PG"]
    for player in league.teams[0].roster[1:]:
        player.eligibleSlots = ["F"] if tool == "compare_starters" else player.eligibleSlots
    league.news = {p.playerId: [news_item(f"About {p.name}")] for p in league.everyone()}
    result = await call(tool, **arguments)
    assert expected <= set(result["player_news"]), result
    assert all(n["story"] == f"About {name}" for name, n in result["player_news"].items())


@pytest.mark.anyio
async def test_bad_input_is_explained():
    assert "Valid teams" in await call("get_team_roster", team_id=77)
    assert "No NBA player" in await call("get_player", name="Nobody Here")


@pytest.mark.anyio
async def test_network_failure_is_explained(monkeypatch, league):
    def offline(*_, **__):
        raise requests.ConnectionError("secret-url")

    monkeypatch.setattr(league.espn_request, "league_get", offline)
    message = await call("get_matchup")
    assert "Could not reach ESPN" in message
    assert "secret-url" not in message


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ESPNAccessDenied("x"), "private"),
        (ESPNInvalidLeague("x"), "no league"),
        (requests.Timeout("x"), "Could not reach"),
    ],
)
def test_fetch_errors_are_translated(monkeypatch, error, message):
    def fail(**_):
        raise error

    monkeypatch.setattr(espn, "League", fail)
    with pytest.raises(LeagueError, match=message):
        fetch_league(Config(league_id=1, year=2027))


def test_cache_expires_and_then_rereads_config(monkeypatch):
    fetched = []
    monkeypatch.setattr(espn, "fetch_league", lambda cfg: fetched.append(cfg) or cfg)
    monkeypatch.setenv("ESPN_LEAGUE_ID", "1")
    cache = LeagueCache()
    cache.get()
    cache.get()
    assert len(fetched) == 1
    monkeypatch.setenv("ESPN_LEAGUE_ID", "2")
    monkeypatch.setattr(espn.time, "monotonic", lambda: float("inf"))
    cache.get()
    assert len(fetched) == 2


@pytest.mark.anyio
async def test_the_same_version_is_reported_everywhere():
    """PyPI and the MCP registry reject or mislabel a release when these differ."""
    listing = json.loads((Path(__file__).parents[1] / "server.json").read_text(encoding="utf-8"))
    async with connect(server.mcp._mcp_server) as client:
        reported = (await client.initialize()).serverInfo.version
    packages = [p["version"] for p in listing["packages"]]
    assert {reported, listing["version"], *packages} == {version("fantasy-basketball-mcp")}
