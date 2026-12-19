"""The score must include tonight's games, not stop at the end of yesterday."""

import pytest

from conftest import NOW
from fantasy_basketball_mcp.analysis import forecast_matchup
from fantasy_basketball_mcp.scores import fetch_score


def test_live_score_wins_over_the_settled_one(data):
    """ESPN adds a day to the settled score overnight; during games only the live one moves."""
    data.league.live[1] = data.league.banked | {"PTS": 294}
    score = fetch_score(data.league, 1, 9)
    assert (score.mine["PTS"]["score"], score.theirs["PTS"]["score"]) == (294, 100)
    assert score.note is None


def test_a_game_counts_once_it_has_tipped_off(data):
    """After tip-off a game leaves the projection, so it has to come from the score."""
    late = NOW.replace(hour=23)
    team = data.league.teams[0]
    before = forecast_matchup(data, team, None, "season", None, late)["my_team"]["projected_final"]["PTS"]
    data.league.live[1] = data.league.banked | {"PTS": 150}
    after = forecast_matchup(data, team, None, "season", None, late)["my_team"]["projected_final"]["PTS"]
    assert after - before == pytest.approx(50)


def test_missing_live_score_falls_back_and_says_so(data):
    data.league.live = {1: None, 2: None}
    score = fetch_score(data.league, 1, 9)
    assert score.mine["PTS"]["score"] == 100
    assert "today's games" in score.note
    result = forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)
    assert "today's games" in result["as_of"]["score_note"]


def test_both_teams_use_the_same_kind_of_score(data):
    """One live side against one settled side would favor the live one."""
    data.league.live = {1: data.league.banked | {"PTS": 294}, 2: None}
    score = fetch_score(data.league, 1, 9)
    assert score.mine["PTS"]["score"] == score.theirs["PTS"]["score"] == 100


def test_past_and_future_matchups_need_no_live_score(data):
    past, future = fetch_score(data.league, 4, 8), fetch_score(data.league, 4, 10)
    assert past.opponent.team_id == 3
    assert past.mine["PTS"]["score"] == 100
    assert (past.note, future.note) == (None, None)
    assert future.mine == {}


def test_bye_has_no_opponent(data, monkeypatch):
    bye = {"schedule": [{"matchupPeriodId": 9, "home": {"teamId": 1}}]}
    monkeypatch.setattr(data.league.espn_request, "league_get", lambda **_: bye)
    score = fetch_score(data.league, 1, 9)
    assert (score.opponent, score.note) == (None, None)
    with pytest.raises(ValueError, match="bye"):
        forecast_matchup(data, data.league.teams[0], None, "season", None, NOW)
    with pytest.raises(ValueError, match="No matchup"):
        fetch_score(data.league, 2, 9)
