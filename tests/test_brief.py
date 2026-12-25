"""The morning brief: what changed since an earlier day, and what to do today."""

import datetime as dt
import json
from dataclasses import replace

import pytest

from conftest import NOW, TODAY, YEAR, league_settings, make_player, raw_teams, tipoff_ms
from fantasy_basketball_mcp import brief_store, config
from fantasy_basketball_mcp.brief import compare, morning_brief
from fantasy_basketball_mcp.brief_store import PlayerThen, Snapshot
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.espn import build_league_data
from fantasy_basketball_mcp.injuries import InjuryReport
from fantasy_basketball_mcp.lineup_check import check_lineup

DAY = dt.timedelta(days=1)
STARTING_SLOTS = ("PG", "G", "UT", "SG")
SLOT_IDS = {"0": 1, "1": 1, "3": 1, "5": 1, "11": 1, "12": 2, "13": 1}  # PG, SG, PF, G, UT, 2 bench, 1 IR


@pytest.fixture
def data(league):
    """Five starting spots for a roster of four, so one is open."""
    config = Config(league_id=1, year=YEAR, team_id=1)
    return build_league_data(league, config, league_settings(SLOT_IDS), raw_teams())


@pytest.fixture
def mine(data):
    """My team, with everyone who plays in a starting spot."""
    team = data.league.get_team_data(1)
    for player, slot in zip(team.roster, STARTING_SLOTS, strict=True):
        player.lineupSlot = slot
    return team


def go_to(league, day):
    league.scoringPeriodId = day
    return NOW + (day - TODAY) * DAY


def brief(data, day=TODAY):
    return morning_brief(data, data.league.get_team_data(1), go_to(data.league, day))


def names(items):
    return [i["name"] for i in items]


# --- What changed --------------------------------------------------------- #


def test_the_first_brief_has_nothing_to_compare_with(data, mine):
    result = brief(data)
    assert result["since"] is None and result["changes"] is None
    assert "first brief" in result["in_words"].lower()


def test_changes_since_yesterday(data, mine):
    before = brief(data, TODAY - 1)
    star = mine.roster[0]
    star.injuryStatus = "OUT"
    result = brief(data)
    changes = result["changes"]
    assert result["since"] == "2026-12-17"
    assert names(changes["my_players"]) == [star.name]
    assert (
        changes["my_players"][0] | {"was": "ACTIVE", "now": "OUT", "change": "newly_hurt"}
        == (changes["my_players"][0])
    )
    chance = changes["win_chance"]
    assert chance["was"] == before["win_probability"] and chance["now"] == result["win_probability"]
    assert chance["change"] < 0
    assert "down" in result["in_words"].lower() and star.name in result["in_words"]


def test_only_the_categories_that_moved_most_are_listed():
    then = replace(snapshot(16, 0.6), categories={"PTS": 0.9, "REB": 0.8, "TO": 0.2, "STL": 0.65, "AST": 0.5})
    now = replace(snapshot(17, 0.4), categories=dict.fromkeys(then.categories, 0.5))
    moved = compare(then, now)["win_chance"]
    assert list(moved["worse_odds_in"]) == ["PTS", "REB"] and list(moved["better_odds_in"]) == ["TO"]
    steady = compare(then, replace(now, win_chance=0.6))
    assert "worse_odds_in" not in steady["win_chance"]


def test_a_player_who_recovers_is_back(data, mine):
    rival = data.league.get_team_data(2).roster[1]
    rival.injuryStatus = "OUT"
    brief(data, TODAY - 1)
    rival.injuryStatus = "ACTIVE"
    changes = brief(data)["changes"]
    assert changes["my_players"] == []
    assert [(p["name"], p["change"]) for p in changes["opponent_players"]] == [(rival.name, "back")]


@pytest.mark.parametrize(
    ("was", "now", "change"), [("DAY_TO_DAY", "OUT", "worse"), ("OUT", "DAY_TO_DAY", "better")]
)
def test_between_doubtful_and_out(data, mine, was, now, change):
    mine.roster[0].injuryStatus = was
    brief(data, TODAY - 1)
    mine.roster[0].injuryStatus = now
    assert [p["change"] for p in brief(data)["changes"]["my_players"]] == [change]


@pytest.mark.parametrize(("moved", "reported"), [(1, []), (10, ["return_moved"])])
def test_only_a_big_change_of_return_date_is_news(data, mine, moved, reported):
    star = mine.roster[0]
    star.injuryStatus = "OUT"
    back = dt.date(2027, 1, 4)

    def due(date):
        return type(data)(**{**vars(data), "injuries": {star.playerId: InjuryReport(date, "")}})

    brief(due(back), TODAY - 1)
    changes = brief(due(back + moved * DAY))["changes"]["my_players"]
    assert [p["change"] for p in changes] == reported


def test_roster_moves_are_changes_not_injuries(data, mine):
    rival = data.league.get_team_data(2)
    brief(data, TODAY - 1)
    dropped = rival.roster.pop()
    rival.roster.append(make_player(950, "New Guy", status="OUT"))
    changes = brief(data)["changes"]
    assert changes["opponent_moves"] == {"added": ["New Guy"], "dropped": [dropped.name]}
    assert changes["opponent_players"] == []


def test_a_new_matchup_does_not_compare_win_chances_or_opponents(data, mine):
    earlier = Snapshot(
        date="2026-12-13", matchup_period=8, opponent_id=3, win_chance=0.9, categories={},
        mine={p.playerId: PlayerThen(p.name, "ACTIVE", None) for p in mine.roster}, theirs={},
    )  # fmt: skip
    brief_store.save(brief_store.team_key(data.config, 1), earlier)
    mine.roster[0].injuryStatus = "OUT"
    result = brief(data)
    assert result["changes"]["win_chance"] is None and result["changes"]["new_matchup"]
    assert result["changes"]["opponent_players"] == []
    assert names(result["changes"]["my_players"]) == [mine.roster[0].name]
    assert "new matchup" in result["in_words"].lower()


def test_asking_twice_in_a_day_still_compares_with_yesterday(data, mine):
    brief(data, TODAY - 1)
    mine.roster[0].injuryStatus = "OUT"
    first, second = brief(data), brief(data)
    assert first["changes"] == second["changes"] and second["changes"]["my_players"]


# --- The saved file ------------------------------------------------------- #


def snapshot(day, chance=0.5):
    return Snapshot(f"2026-12-{day}", 9, 2, chance, {"PTS": 0.5}, {1: PlayerThen("A", "OUT", None)}, {})


def test_saved_snapshots_come_back_the_same_and_old_ones_go():
    for day in (15, 16, 17):
        brief_store.save("1-2027-1", snapshot(day))
    assert brief_store.load_before("1-2027-1", "2026-12-17") == snapshot(16)
    assert brief_store.load_before("1-2027-1", "2026-12-16") is None
    assert brief_store.load_before("1-2027-2", "2026-12-17") is None


def test_teams_do_not_overwrite_each_other():
    brief_store.save("1-2027-1", snapshot(16))
    brief_store.save("1-2027-2", snapshot(16, chance=0.9))
    assert brief_store.load_before("1-2027-1", "2026-12-17").win_chance == 0.5


@pytest.mark.parametrize(
    "content", ["not json", "[]", '{"teams": {"1-2027-1": [{"date": 3}]}}', '{"teams": 5}']
)
def test_a_damaged_file_is_ignored_then_replaced(content):
    path = brief_store.path()
    path.parent.mkdir(parents=True)
    path.write_text(content)
    assert brief_store.load_before("1-2027-1", "2026-12-17") is None
    brief_store.save("1-2027-1", snapshot(16))
    assert brief_store.load_before("1-2027-1", "2026-12-17") == snapshot(16)


def test_a_brief_that_cannot_be_saved_still_arrives_and_says_so(data, mine, monkeypatch):
    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(brief_store.os, "replace", full)
    result = brief(data)
    assert result["win_probability"] and "could not be saved" in result["warning"]
    assert [p.name for p in brief_store.path().parent.iterdir()] == []  # no half-written file left


def test_the_file_has_no_login_or_manager_ids(data, mine):
    brief(data)
    text = brief_store.path().read_text()
    assert brief_store.path().parent == config.config_path().parent
    assert "AAAAAAAA" not in text and "swid" not in text.lower()
    assert set(json.loads(text)["teams"]) == {"1-2027-1"}


# --- Today's lineup ------------------------------------------------------- #


def test_a_good_lineup_needs_no_change(data, mine):
    lineup = check_lineup(data, mine, NOW)
    assert lineup["verdict"] == "fine" and lineup["start"] == lineup["sit"] == []


def test_someone_with_a_game_is_on_the_bench_beside_an_empty_spot(data, mine):
    benched = mine.roster[1]
    benched.lineupSlot = "BE"
    lineup = check_lineup(data, mine, NOW)
    assert lineup["verdict"] == "change"
    assert (lineup["start"], lineup["sit"]) == ([benched.name], [])
    assert lineup["cost_of_leaving_it"] > 0
    assert benched.name in lineup["in_words"]


def crowded(mine, benched_scale):
    """A fifth starter's worth of players for five spots, plus one more on the bench."""
    mine.roster.append(make_player(150, "Fifth", scale=0.8, slot="PF"))
    mine.roster.append(make_player(151, "Benched", scale=benched_scale, slot="BE"))


def test_a_much_better_player_on_a_full_bench(data, mine):
    crowded(mine, benched_scale=2.5)
    lineup = check_lineup(data, mine, NOW)
    assert lineup["start"] == ["Benched"] and len(lineup["sit"]) == 1


def test_a_swap_that_hardly_matters_is_not_suggested(data, mine):
    crowded(mine, benched_scale=0.805)
    assert check_lineup(data, mine, NOW)["verdict"] == "fine"


def test_a_player_ruled_out_leaves_an_empty_spot(data, mine):
    crowded(mine, benched_scale=0.7)
    mine.roster[4].injuryStatus = "OUT"
    lineup = check_lineup(data, mine, NOW)
    assert lineup["start"] == ["Benched"] and lineup["not_playing"] == ["Fifth"]


def test_spots_of_players_whose_games_began_are_taken(data, mine):
    """Five spots, four locked by games under way, and two bench players from a team that plays later."""
    data.league.pro_schedule[3] = {str(TODAY): [{"date": tipoff_ms(TODAY, 22)}]}
    for i, scale in enumerate((2.0, 1.9)):
        mine.roster.append(make_player(160 + i, f"Late {i}", scale=scale, slot="BE", team="NOP"))
    lineup = check_lineup(data, mine, NOW.replace(hour=20))
    assert lineup["start"] == ["Late 0"] and lineup["sit"] == lineup["not_playing"] == []


def test_no_games_today(data, mine):
    data.league.scoringPeriodId = TODAY - 1
    assert check_lineup(data, mine, NOW - DAY)["verdict"] == "no_games"


# --- What to do ----------------------------------------------------------- #


def test_nothing_to_do(data, mine):
    data.league.agents = []
    result = brief(data)
    assert result["to_do"] == [] and "nothing to do today" in result["in_words"].lower()


def test_a_useful_pickup_is_on_the_list(data, mine):
    data.league.agents = [make_player(990, "Hidden Gem", scale=2.5, slot="")]
    result = brief(data)
    assert result["pickups"]["worth_it"]
    assert any("Hidden Gem" in item for item in result["to_do"])


def test_no_pickup_is_suggested_without_adds_left(data, mine):
    data.league.agents = [make_player(990, "Hidden Gem", scale=2.5, slot="")]
    spent = {1: type(data.team_moves[1])(**{**vars(data.team_moves[1]), "by_matchup": {9: 4}})}
    result = brief(type(data)(**{**vars(data), "team_moves": spent}))
    assert not result["pickups"]["worth_it"] and "No adds left" in result["pickups"]["in_words"]
    assert not any("Hidden Gem" in item for item in result["to_do"])


def test_everyone_named_can_have_news(data, mine):
    from fantasy_basketball_mcp.brief import people

    brief(data, TODAY - 1)
    mine.roster[0].injuryStatus = "DAY_TO_DAY"
    data.league.agents = [make_player(990, "Hidden Gem", scale=2.5, slot="")]
    assert {mine.roster[0].name, "Hidden Gem"} <= set(people(brief(data)))
