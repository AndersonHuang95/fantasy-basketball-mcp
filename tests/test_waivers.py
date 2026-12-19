"""Players on waivers must never look like free agents."""

import datetime as dt
import json
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest
import requests

from conftest import NOW
from fantasy_basketball_mcp import server
from fantasy_basketball_mcp.analysis import make_builder
from fantasy_basketball_mcp.pickups import pickup_status
from fantasy_basketball_mcp.season import NBA_TIMEZONE
from fantasy_basketball_mcp.trade_tools import analyze_trade
from fantasy_basketball_mcp.waivers import Waiver, fetch_waivers, parse_waivers


def clears(day, hour=3):
    return Waiver(dt.datetime(2026, 12, day, hour, tzinfo=NBA_TIMEZONE))


def status(data, waiver):
    """Agent 0 has games on Friday the 18th (today) and Sunday the 20th, the last day of the matchup."""
    data = replace(data, waivers={900: waiver} if waiver else {})
    return pickup_status(data.league.agents[0], make_builder(data, "season", now=NOW))


def test_espn_waiver_entries_are_parsed():
    payload = {
        "players": [
            {"id": 1, "status": "WAIVERS", "waiverProcessDate": 1797667200000},
            {"id": 2, "status": "WAIVERS"},
            {"id": 3, "status": "FREEAGENT"},
        ]
    }
    assert parse_waivers(payload) == {1: clears(19), 2: Waiver(None)}


def test_only_games_after_clearing_count(data):
    assert status(data, None) == {"usable_games_this_matchup": 2}
    assert status(data, clears(19))["usable_games_this_matchup"] == 1
    same_day = status(data, clears(20))  # clears at 3 AM, plays that night
    assert same_day["usable_games_this_matchup"] == 1
    assert "Sun Dec 20" in same_day["waivers"]["caveat"]


def test_clearing_after_the_matchup_is_called_out(data):
    result = status(data, clears(21))
    assert result["usable_games_this_matchup"] == 0
    assert "Cannot help in this matchup" in result["waivers"]["caveat"]


def test_unknown_clear_date_promises_nothing(data):
    result = status(data, Waiver(None))
    assert result["usable_games_this_matchup"] is None
    assert "no clear date" in result["waivers"]["caveat"]


def test_trades_do_not_fill_a_spot_from_waivers(data):
    def fill_in(waivers):
        league = replace(data, waivers=waivers)
        give, receive = ["Player 100"], ["Player 201", "Player 202"]
        result = analyze_trade(league, league.league.teams[0], give, receive, "season", None, (), NOW)
        return result["partner"]["fills_open_spot_with"], result["basis"]

    assert fill_in({})[0] == ["Agent 0"]
    assert fill_in({900: clears(19)})[0] == ["Agent 1"]
    assert "may be on waivers" in fill_in(None)[1]


def test_lists_are_separate_and_missing_data_is_flagged(data, monkeypatch):
    monkeypatch.setattr(server._cache, "get", lambda: replace(data, waivers={900: clears(19)}))
    result = server.get_free_agents.__wrapped__(stat_window="season")
    assert [p["name"] for p in result["on_waivers"]] == ["Agent 0"]
    assert "Agent 0" not in [p["name"] for p in result["free_agents"]]
    assert "warning" not in result
    monkeypatch.setattr(server._cache, "get", lambda: data)
    assert "may be on waivers" in server.get_free_agents.__wrapped__(stat_window="season")["warning"]


@pytest.mark.parametrize("failure", [requests.ConnectionError("down"), KeyError("players")])
def test_a_failed_lookup_is_unknown_not_empty(failure):
    def league_get(**_):
        raise failure

    assert fetch_waivers(NS(espn_request=NS(league_get=league_get))) is None


def test_the_request_asks_only_for_waiver_players():
    sent = {}

    def league_get(params, headers):
        sent.update(json.loads(headers["x-fantasy-filter"]))
        return {"players": []}

    assert fetch_waivers(NS(espn_request=NS(league_get=league_get))) == {}
    assert sent["players"]["filterStatus"]["value"] == ["WAIVERS"]
