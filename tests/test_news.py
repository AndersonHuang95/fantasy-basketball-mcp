"""Recent news on the players a tool recommends."""

import pytest
import requests

from conftest import NOW, YEAR, news_item, stat_line
from fantasy_basketball_mcp.news import MAX_STORY, attach_news, fetch_player


def attach(data, *names):
    return attach_news(data, {"advice": "x"}, names, NOW)


def test_newest_written_report_is_attached_with_its_age(data):
    data.league.news[100] = [
        news_item("", "2026-12-18T16:00:00Z", "Dunk video", kind="Media"),
        news_item("Older", "2026-12-14T17:00:00Z"),
        news_item("His role is shrinking.", "2026-12-16T17:00:00Z", "Quiet night"),
    ]
    result = attach(data, "Player 100", "Player 101")
    assert result["advice"] == "x"
    assert result["player_news"] == {
        "Player 100": {
            "published": "2026-12-16T17:00:00Z", "days_old": 2.0,
            "headline": "Quiet night", "story": "His role is shrinking.",
        }
    }  # fmt: skip
    assert result["no_recent_news"] == ["Player 101"]  # checked, and nothing to report
    assert "news_unavailable" not in result


def test_old_news_is_left_out_and_long_stories_are_cut(data):
    data.league.news = {100: [news_item("Old", "2026-11-01T00:00:00Z")], 101: [news_item("y" * 2000)]}
    news = attach(data, "Player 100", "Player 101")["player_news"]
    assert set(news) == {"Player 101"}
    assert attach(data, "Player 100")["no_recent_news"] == ["Player 100"]
    assert len(news["Player 101"]["story"]) == MAX_STORY


@pytest.mark.parametrize("bad", [{}, {"news": None}, {"news": {"feed": [{"type": "Rotowire"}]}}])
def test_odd_feeds_mean_no_news(data, bad):
    data.league.espn_request.get_player_news = lambda _: bad
    assert attach(data, "Player 100")["player_news"] == {}


def test_a_failed_news_call_never_breaks_the_advice(data):
    def feed(player_id):
        if player_id == 100:
            raise requests.ConnectionError("secret-url")
        return {"news": {"feed": [news_item("Fine")]}}

    data.league.espn_request.get_player_news = feed
    result = attach(data, "Player 100", "Player 101")
    assert result["news_unavailable"] == ["Player 100"]
    assert "no_recent_news" not in result  # not reached is not the same as nothing to report
    assert set(result["player_news"]) == {"Player 101"}


def test_each_player_is_fetched_once(data):
    asked = []
    data.league.espn_request.get_player_news = lambda i: asked.append(i) or {}
    attach(data, "Player 100", "Player 100", "Nobody Known")
    assert asked == [100]


def test_player_card_includes_recent_windows(data):
    player = data.league.teams[0].roster[0]
    player.stats[f"{YEAR}_last_7"] = {"avg": stat_line(1.5), "total": {"GP": 3}}
    card = fetch_player(data, 100)
    assert card.stats[f"{YEAR}_last_7"]["avg"]["MIN"] == 45
    assert fetch_player(data, 424242) is None
