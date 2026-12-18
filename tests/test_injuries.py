"""Reading ESPN's public injury report."""

import datetime as dt

import pytest
import requests

from fantasy_basketball_mcp import injuries


def entry(player_id=7, date="2026-12-26", comment="Out a week."):
    return {
        "athlete": {"links": [{"href": f"https://www.espn.com/nba/player/_/id/{player_id}/some-name"}]},
        "details": {"returnDate": date},
        "shortComment": comment,
    }


def payload(*entries):
    return {"injuries": [{"displayName": "Boston Celtics", "injuries": list(entries)}]}


def test_reports_are_keyed_by_player_id():
    assert injuries.parse_injuries(payload(entry())) == {
        7: injuries.InjuryReport(dt.date(2026, 12, 26), "Out a week.")
    }


def test_unusable_entries_are_skipped():
    no_link = entry() | {"athlete": {}}
    no_details = {k: v for k, v in entry().items() if k != "details"}
    assert injuries.parse_injuries(payload(no_link, no_details, entry(date="soon"))) == {}


@pytest.mark.parametrize("failure", [requests.Timeout(), ValueError("not json")])
def test_an_outage_is_not_fatal(monkeypatch, failure):
    def fail(*_, **__):
        raise failure

    monkeypatch.setattr(injuries.requests, "get", fail)
    assert injuries.fetch_injuries() is None
