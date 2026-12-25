"""The backtest must not peek at games that had not been played yet."""

from types import SimpleNamespace

import pytest

import history
import plans
import replay
from conftest import stat_line
from fantasy_basketball_mcp.projection import PlayerOutlook
from fantasy_basketball_mcp.simulation import MatchupOdds
from history import STAT_IDS, Player, add_up, known_rates, missed_in_a_row
from pickups import rated_like_the_app
from replay import BENCHED, margin_of_error, outcome, spreadsheet_forecasts, spreadsheet_total


def player(days, future_points=15.0):
    blank = dict.fromkeys(STAT_IDS, 0.0)
    games = {d: stat_line() if d in days else blank for d in range(1, 21)}
    games |= {d: stat_line(PTS=future_points) for d in range(21, 30)}
    return Player(frozenset({11}), stat_line(), games)


def test_forecasts_ignore_games_not_yet_played():
    days = range(1, 21)
    assert known_rates(player(days), 21) == known_rates(player(days, future_points=99.0), 21)
    assert known_rates(player(days, 99.0), 25)["PTS"] > known_rates(player(days, 99.0), 21)["PTS"]


def test_missed_games_are_counted_back_from_today():
    assert missed_in_a_row(player(range(1, 18)), 21) == 3
    assert missed_in_a_row(player(range(1, 21)), 21) == 0


def test_percentages_come_from_total_shots():
    total = add_up([stat_line(FGM=1.0, FGA=1.0), stat_line(FGM=1.0, FGA=9.0)])
    assert total["FG%"] == pytest.approx(0.2)


def test_fewer_turnovers_win_the_replay_too():
    assert outcome({"TO": 5, "PTS": 10}, {"TO": 9, "PTS": 10}, ("TO", "PTS")) == 1.0
    assert outcome({"TO": 5, "PTS": 9}, {"TO": 9, "PTS": 10}, ("TO", "PTS")) == 0.5


def test_related_results_widen_the_margin():
    separate = [(str(i), float(i % 2)) for i in range(100)]
    related = [(str(i // 20), float((i // 20) % 2)) for i in range(100)]
    average, margin = margin_of_error(separate)
    assert average == 0.5
    assert margin < margin_of_error(related)[1]


def test_an_injured_star_keeps_their_rating():
    """Otherwise the pickup backtest would drop stars, which the app never does."""
    star = PlayerOutlook(1, "Star", frozenset({11}), {}, 8.0 - BENCHED, frozenset({5}), missed_games=4)
    fixed = rated_like_the_app([star], [5, 6])[0]
    assert fixed.value == 8.0
    assert not fixed.can_play(5)


def test_the_spreadsheet_adds_season_averages_to_the_score_so_far(monkeypatch):
    blank = dict.fromkeys(STAT_IDS, 0.0)
    healthy = Player(
        frozenset({11}), None, {1: stat_line(PTS=10.0), 2: stat_line(PTS=20.0), 5: stat_line(PTS=99.0)}
    )
    hurt = Player(frozenset({11}), None, {1: stat_line(PTS=10.0), **dict.fromkeys((2, 3, 4, 5), blank)})
    past = history.League({11: 2}, ("PTS",), {}, [], {5: {1: [(1, 11), (2, 11), (3, history.IR_SLOT)]}})
    monkeypatch.setattr(replay, "league", lambda _: past)
    monkeypatch.setattr(replay, "players", lambda _: {1: healthy, 2: hurt, 3: healthy})
    assert spreadsheet_total(2026, 1, [5], stat_line(PTS=100.0))["PTS"] == 115.0


def test_the_spreadsheet_learns_only_from_other_seasons():
    """Leads always won in 2025 and always lost in 2026, so each season teaches the other the wrong lesson."""
    rows = [{"season": s, "spreadsheet": 3, "won": w} for s, w in ((2025, 1.0), (2026, 0.0))]
    first, second = spreadsheet_forecasts(rows)
    assert first["forecast"] == 0.5  # from 2026, where a lead was worth nothing
    assert second["forecast"] > 0.95


def test_asking_for_a_season_that_is_not_downloaded_stops_early(monkeypatch):
    monkeypatch.setattr(history, "downloaded_seasons", lambda _: [2025, 2026])
    assert history.chosen_seasons("league", None) == [2025, 2026]
    assert history.chosen_seasons("league", [2026]) == [2026]
    with pytest.raises(SystemExit, match="2019"):
        history.chosen_seasons("league", [2019])


def outlook(pid, value):
    return PlayerOutlook(pid, str(pid), frozenset({11}), {}, value, frozenset({5}))


class Points:
    """A week where the win chance is the roster's total value, in hundredths."""

    def odds(self, roster):
        return MatchupOdds(sum(p.value for p in roster) / 100, 0.0, 0.0, {}, {})


def plan_for(free_agents, real_value):
    """``real_value`` says what each player turned out to be worth."""
    roster = [outlook(1, 20.0), outlook(2, 5.0), outlook(3, 4.0), outlook(4, 3.0)]
    pool = [outlook(pid, value) for pid, value in free_agents]
    now = SimpleNamespace(
        key="k", when="full week", season=2026, roster=roster, candidates=pool, hottest=pool[::-1],
        week=Points(), result=lambda players: (sum(real_value.get(p.player_id, 0) for p in players), 0.0),
    )  # fmt: skip
    return plans.try_plan(now)


def test_a_plan_is_scored_after_every_move():
    trial = plan_for([(10, 9.0), (11, 8.0)], {4: 1, 3: 2, 10: 5, 11: 9})
    assert trial.promised == pytest.approx([0.06, 0.10])  # 9 for 3, then 8 for 4
    assert [wins for wins, _ in trial.real] == [4, 11]
    assert (trial.step(1)[0], trial.step(2)[0]) == (4, 7)
    assert trial.promised_step(2) == pytest.approx(0.04)
    assert trial.hottest[0] == 11  # the same two players, for the same two weakest


def test_no_useful_pickup_means_no_plan():
    trial = plan_for([(10, 1.0)], {})
    assert (trial.moves, trial.total, trial.plan) == (0, 0.0, (0.0, 0.0))
    assert not plans.planned_by_the_app(trial)


def test_a_plan_never_drops_its_own_pickups():
    trial = plan_for([(10 + i, 6.0 + i) for i in range(6)], {i: 100 for i in range(10, 16)})
    assert trial.moves == 3  # the star is worth more than anyone available
    assert trial.plan[0] == 300


@pytest.mark.parametrize(("chance", "planned"), [(0.05, False), (0.5, True), (0.95, False)])
def test_only_close_weeks_are_judged(chance, planned):
    trial = plans.PlanTrial("k", "full week", 2026, chance, [0.03], [(1.0, 1.0)], (0.0, 0.0))
    assert plans.planned_by_the_app(trial) == planned


def test_the_report_separates_plans_that_only_add_up_together(capsys):
    def trial(key, promised, won):
        return plans.PlanTrial(
            key, "full week", 2026, 0.5, promised, [(won, 0.0)] * len(promised), (0.0, 0.0)
        )

    plans.report([trial("a", [0.04, 0.07], 1.0), trial("b", [0.08], 0.0), trial("c", [0.02, 0.03], 0.0)])
    question = next(line for line in capsys.readouterr().out.splitlines() if "THE QUESTION" in line)
    assert question.split()[7:10] == ["1", "wins", "+100.0%"], question
