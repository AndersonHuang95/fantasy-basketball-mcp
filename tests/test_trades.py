"""Judging and finding trades over the fake league."""

from dataclasses import replace

import pytest

from conftest import NOW, TODAY, make_player, tipoff_ms
from fantasy_basketball_mcp.analysis import make_builder
from fantasy_basketball_mcp.trade import RosterRules, fit_roster, swap
from fantasy_basketball_mcp.trade_search import QuickOdds, typical_week
from fantasy_basketball_mcp.trade_tools import TradeDesk, analyze_trade, find_trades, season_frames


def trade(data, give, receive, dates=None, punt=()):
    return analyze_trade(data, data.league.teams[0], give, receive, "season", dates, punt, NOW)


def change(side, frame="regular_season"):
    return side[frame]["win_probability"]["change"]


def test_lopsided_trade_shows_both_sides(data):
    result = trade(data, ["Player 103"], ["Player 200"])
    assert change(result["my_team"]) > 0
    assert change(result["partner"]) < 0
    assert "hurts the partner" in result["verdict"]


def test_both_sides_are_described_in_words(data):
    result = trade(data, ["Player 103"], ["Player 200"])
    mine, theirs = result["my_team"]["in_words"], result["partner"]["in_words"]
    assert mine["overall"].startswith("Your chance of winning a typical matchup")
    assert theirs["overall"].startswith("Their chance of winning a typical matchup")
    assert int(mine["rating"].split("/")[0]) > 5 > int(theirs["rating"].split("/")[0])


def test_mirror_trade_is_neutral(data):
    result = trade(data, ["Player 101"], ["Player 201"])
    assert change(result["my_team"]) == 0
    assert result["verdict"] == "Too close to call for both teams."


def test_uneven_trade_forces_a_drop_and_fills_the_open_spot(data):
    result = trade(data, ["Player 100"], ["Player 201", "Player 202"])
    assert result["my_team"]["must_drop"] == ["Player 103"]
    assert result["partner"]["fills_open_spot_with"] == ["Agent 0"]


def test_depth_does_not_beat_a_star_when_it_sits_on_the_bench(data):
    """The V0 failure: adding up z-scores favours quantity that never starts."""
    star = make_player(100, "Star", scale=2.0)
    data.league.teams[0].roster[0] = star
    result = trade(data, ["Star"], ["Player 200", "Player 201"])
    assert change(result["my_team"]) < 0


def test_long_injury_lowers_trade_value(data):
    healthy = trade(data, ["Player 103"], ["Player 200"])
    data.league.teams[1].roster[0].injuryStatus = "OUT"
    hurt = trade(data, ["Player 103"], ["Player 200"], dates={"Player 200": "2027-01-20"})
    assert change(hurt["my_team"]) < change(healthy["my_team"])
    assert "your input" in hurt["assumptions"]["Player 200"]


@pytest.mark.parametrize(
    ("give", "receive", "message"),
    [
        (["Nobody"], ["Player 200"], "No rostered player"),
        (["Player"], ["Player 200"], "ambiguous"),
        (["Player 200"], ["Player 201"], "not Team 1"),
        (["Player 100"], ["Player 101"], "already on this team"),
        (["Player 100"], ["Player 200", "Player 300"], "one partner"),
        (["Player 100", "player 100"], ["Player 200"], "listed twice"),
    ],
)
def test_invalid_trades_explain_themselves(data, give, receive, message):
    with pytest.raises(ValueError, match=message):
        trade(data, give, receive)


def test_fixture_clock_is_before_tipoff():
    assert tipoff_ms(TODAY) > NOW.timestamp() * 1000


def test_open_spot_goes_to_a_healthy_free_agent(data):
    data.league.agents[0].injuryStatus = "DAY_TO_DAY"
    result = trade(data, ["Player 100"], ["Player 201", "Player 202"])
    assert result["partner"]["fills_open_spot_with"] == ["Agent 1"]


def test_player_without_stats_still_fills_a_roster_spot(data):
    data.league.teams[0].roster[3].stats = {}
    result = trade(data, ["Player 101"], ["Player 201"])
    assert result["my_team"]["fills_open_spot_with"] == []
    with pytest.raises(ValueError, match="No stats"):
        trade(data, ["Player 103"], ["Player 200"])


# --- injured reserve -------------------------------------------------------


def rostered(data, *players):
    return make_builder(data, "season", now=NOW).build_all(players)[0]


RULES = RosterRules({"UT": 2}, active_spots=2, ir_spots=1)


def test_returning_player_takes_an_active_spot_and_the_weakest_goes(data):
    star = make_player(1, "Star", scale=2.0, slot="IR", status="OUT")
    builder = make_builder(data, "season", {"Star": "2026-12-28"}, (star,), NOW)
    players, _ = builder.build_all([star, make_player(2, scale=1.0), make_player(3, scale=0.5)])
    fit = fit_roster(players, RULES, [], TODAY)
    assert fit.dropped == ()
    assert [(gone.player_id, back.player_id) for gone, back in fit.dropped_later] == [(3, 1)]
    weakest = next(p for p in fit.players if p.player_id == 3)
    back = builder.data.calendar.period_of(builder.return_dates["star"])
    assert weakest.game_periods and max(weakest.game_periods) < back


def test_returning_player_can_be_the_one_to_go(data):
    data.league.teams[0].roster.append(make_player(105, "Scrub", scale=0.1, slot="IR", status="OUT"))
    result = trade(data, ["Player 101"], ["Player 201"], dates={"Scrub": "2026-12-28"})
    assert result["my_team"]["drops_later"] == ["Scrub, when due back from injured reserve"]


def test_season_ending_injury_goes_before_a_healthy_player(data):
    star = make_player(1, "Star", scale=2.0, status="OUT")
    builder = make_builder(data, "season", {"Star": "2027-06-01"}, (star,), NOW)
    players, _ = builder.build_all([star, make_player(2), make_player(3, scale=0.5)])
    assert [p.player_id for p in fit_roster(players, RULES, [], TODAY).dropped] == [1]


def test_healthy_player_parked_on_ir_needs_a_spot_now(data):
    players = rostered(data, make_player(1, slot="IR"), make_player(2, scale=0.9), make_player(3, scale=0.5))
    assert [p.player_id for p in fit_roster(players, RULES, [], TODAY).dropped] == [3]


def test_injured_arrival_uses_the_ir_spot_only_if_it_is_free(data):
    mine = rostered(data, make_player(1), make_player(2))
    hurt = rostered(data, make_player(9, status="OUT"))
    assert next(p for p in swap(mine, mine[:1], hurt, 1) if p.player_id == 9).on_ir
    taken = rostered(data, make_player(1), make_player(2), make_player(3, slot="IR", status="OUT"))
    assert not next(p for p in swap(taken, taken[:1], hurt, 1) if p.player_id == 9).on_ir
    healthy = rostered(data, make_player(9, slot="IR"))
    assert not next(p for p in swap(mine, mine[:1], healthy, 1) if p.player_id == 9).on_ir


# --- time frames, builds and punts -----------------------------------------


def test_playoffs_are_judged_separately(data):
    data.league.settings.reg_season_count = 12
    regular, playoffs = season_frames(data, TODAY)
    assert regular.periods[0] == TODAY + 1
    assert playoffs.periods[0] == regular.periods[-1] + 1
    assert (regular.matchup_days, playoffs.matchup_days) == (7, 7)
    result = trade(data, ["Player 103"], ["Player 200"])
    assert change(result["my_team"]) > 0
    assert change(result["my_team"], "playoffs") > 0


def test_last_days_of_the_regular_season_are_not_judged_alone(data):
    data.league.settings.reg_season_count = 9  # this matchup is the last; two days are left
    assert [f.name for f in season_frames(data, TODAY)] == ["playoffs"]
    data.league.settings.reg_season_count = 15  # no playoffs scheduled, so two days must do
    assert [f.name for f in season_frames(data, 95)] == ["regular_season"]


def test_a_player_back_for_the_playoffs_helps_only_there(data):
    data.league.settings.reg_season_count = 12
    star = data.league.teams[1].roster[0]
    star.injuryStatus = "OUT"
    result = trade(data, ["Player 102"], ["Player 200"], dates={"Player 200": "2027-01-11"})
    assert change(result["my_team"], "playoffs") > change(result["my_team"])


def test_punting_changes_what_a_trade_is_worth(data):
    """A blocks specialist is worth less to a team that has given up on blocks."""
    data.league.teams[1].roster[2] = make_player(202, "Blocker", scale=0.9, BLK=4.0)
    normal = trade(data, ["Player 101"], ["Blocker"])
    punting = trade(data, ["Player 101"], ["Blocker"], punt=["blk"])
    assert punting["punting"] == ["BLK"]
    assert change(punting["my_team"]) < change(normal["my_team"])
    assert change(punting["partner"]) == change(normal["partner"])  # it is my punt, not theirs


def test_weak_categories_are_suggested_as_punts_until_confirmed(data):
    for p in data.league.teams[0].roster:
        p.stats["2027_total"]["avg"]["BLK"] = 0.05
    suggested = trade(data, ["Player 101"], ["Player 201"])
    assert "BLK" in suggested["my_team"]["build"]["before"]["weak"]
    assert suggested["my_team"]["possible_punts"] == ["BLK"]
    assert "possible_punts" not in suggested["partner"]  # we cannot know their plans
    assert trade(data, ["Player 101"], ["Player 201"], punt=["BLK"])["my_team"]["possible_punts"] == []


@pytest.mark.parametrize(
    ("punt", "message"),
    [(["Dunks"], "Not a category"), (["PTS", "REB", "AST", "STL", "BLK"], "no way to win")],
)
def test_bad_punts_are_explained(data, punt, message):
    with pytest.raises(ValueError, match=message):
        trade(data, ["Player 101"], ["Player 201"], punt=punt)


# --- finding trades --------------------------------------------------------


def specialists(data):
    """Team 1 has passers and needs blocks; team 2 is the reverse."""
    for team, stats in ((0, {"AST": 9.0, "BLK": 0.1}), (1, {"AST": 1.0, "BLK": 2.5})):
        for player in data.league.teams[team].roster:
            player.stats["2027_total"]["avg"] |= stats
            player.stats["2027_projected"] = player.stats["2027_total"]
    return data


def find(data, **kwargs):
    options = {"partner_id": None, "untouchable": [], "punt": [], "return_dates": None, "limit": 3}
    return find_trades(data, data.league.teams[0], **(options | kwargs), now=NOW)


def test_finder_returns_only_deals_that_help_both_teams(data):
    result = find(specialists(data))
    assert result["trades"]
    gains = [min(change(d["my_team"]), change(d["partner_team"])) for d in result["trades"]]
    assert all(g >= 0.01 for g in gains)
    assert gains == sorted(gains, reverse=True)
    best = result["trades"][0]
    assert best["partner"]["team_id"] == 2
    assert "AST" in best["pitch"]["partner_gains"]
    assert "BLK" in best["pitch"]["partner_gives_up"]


def test_found_deals_are_described_in_words(data):
    best = find(specialists(data))["trades"][0]
    assert "assists" in best["my_team"]["in_words"]["summary"] + best["partner_team"]["in_words"]["summary"]


def test_finder_respects_untouchables_and_the_chosen_partner(data):
    specialists(data)
    blocked = find(data, untouchable=["Player 100", "Player 200"])
    names = {n for d in blocked["trades"] for n in (*d["give"], *d["receive"])}
    assert names
    assert not names & {"Player 100", "Player 200"}
    assert all(d["partner"]["team_id"] == 3 for d in find(data, partner_id=3)["trades"])
    with pytest.raises(ValueError, match="itself"):
        find(data, partner_id=1)


def test_finder_agrees_with_judging_the_same_deal(data):
    """My punt must not change how the partner's side is judged."""
    specialists(data)
    deal = find(data, punt=["BLK"])["trades"][0]
    checked = analyze_trade(
        data, data.league.teams[0], deal["give"], deal["receive"], "blend", None, ["BLK"], NOW
    )
    assert change(deal["my_team"]) == pytest.approx(change(checked["my_team"]), abs=0.03)
    assert change(deal["partner_team"]) == pytest.approx(change(checked["partner"]), abs=0.03)


def test_partner_rates_my_players_without_my_punt(data, monkeypatch):
    seen = []
    original = TradeDesk.judge

    def spy(self, team_id, partner_id, outgoing, incoming, punted=()):
        seen.append((team_id, {p.player_id: p.value for p in incoming}))
        return original(self, team_id, partner_id, outgoing, incoming, punted)

    monkeypatch.setattr(TradeDesk, "judge", spy)
    find(specialists(data), punt=["AST"])
    mine, _ = make_builder(data, "blend", now=NOW).build_all(data.league.teams[0].roster)
    full = {p.player_id: p.value for p in mine}
    partner_views = [incoming for team_id, incoming in seen if team_id != 1]
    assert partner_views
    assert all(value == pytest.approx(full[pid]) for view in partner_views for pid, value in view.items())


def test_finder_says_so_when_nothing_helps_both(data):
    result = find(data, untouchable=[f"Player {t}0{i}" for t in (2, 3, 4) for i in range(4)])
    assert result["trades"] == []
    assert "No 1-for-1" in result["summary"]


def test_quick_estimate_agrees_with_the_full_simulation(data):
    specialists(data)
    desk = TradeDesk.open(data, make_builder(data, "season", now=NOW), [], 3000)
    weeks = {
        p.player_id: typical_week(p, desk.models[0].frame) for roster in desk.rosters.values() for p in roster
    }
    rosters = {
        tid: r[:3] for tid, r in desk.rosters.items()
    }  # nobody on the bench, so both see the same team
    model_fits = {
        tid: fit_roster(r, replace(desk.rules, active_spots=3), [], TODAY) for tid, r in rosters.items()
    }
    for tid, fit in model_fits.items():
        quick = QuickOdds(tid, rosters, weeks, data.categories).now
        assert quick == pytest.approx(desk.models[0].odds(tid, fit).win_share, abs=0.12)
