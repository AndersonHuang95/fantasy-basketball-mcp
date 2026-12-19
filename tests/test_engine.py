"""Lineup, calendar, projection, simulation and valuation maths."""

import datetime as dt
import itertools
import random
import statistics

import pytest

from conftest import make_player, stat_line
from fantasy_basketball_mcp.attendance import games_played_moments, play_probabilities
from fantasy_basketball_mcp.constants import CATEGORIES, COMPONENTS, PLAY_PROB_AFTER_MISSING
from fantasy_basketball_mcp.lineup import optimal_starters
from fantasy_basketball_mcp.projection import PlayerOutlook, project_team, to_components
from fantasy_basketball_mcp.season import SeasonCalendar
from fantasy_basketball_mcp.simulation import (
    category_totals,
    matchup_odds,
    sample_weeks,
    win_probability_range,
)
from fantasy_basketball_mcp.valuation import Baseline, per_game, projection_rates


def outlook(pid, value=1.0, scale=1.0, slots=("UT",), games=range(1, 8), **kwargs):
    return PlayerOutlook(
        pid, f"P{pid}", frozenset(slots), to_components(stat_line(scale)), value, frozenset(games), **kwargs
    )


# --- lineup ---------------------------------------------------------------


def test_lineup_reshuffles_to_fit_everyone():
    # The guard-eligible star must move to UT so the PG-only player fits.
    players = [(1, frozenset({"PG", "UT"})), (2, frozenset({"PG"}))]
    assert optimal_starters(players, {"PG": 1, "UT": 1}) == {1, 2}


def test_lineup_benches_the_worst_when_a_position_is_full():
    centers = [(i, frozenset({"C"})) for i in (1, 2, 3)]
    assert optimal_starters(centers, {"C": 2, "PG": 1}) == {1, 2}


def test_lineup_matches_brute_force():
    rng = random.Random(7)  # noqa: S311
    slots = {"PG": 1, "SG": 1, "C": 1, "UT": 1}
    flat = list(slots)
    for _ in range(150):
        values = sorted((rng.random() for _ in range(6)), reverse=True)
        players = [(i, frozenset(rng.sample(flat, rng.randint(1, 3)))) for i in range(6)]
        best = max(
            sum(values[pid] for pid, slot in zip(combo, flat, strict=True) if slot in players[pid][1])
            for combo in itertools.permutations(range(6), len(flat))
        )
        assert sum(values[i] for i in optimal_starters(players, slots)) == pytest.approx(best)


# --- calendar -------------------------------------------------------------


def test_calendar_weeks_run_monday_to_sunday():
    cal = SeasonCalendar(dt.date(2026, 10, 20), {1: (1,), 9: (9,), 14: (14, 15)}, 160)
    assert [str(cal.date_of(p)) for p in (cal.days_in_matchup(9)[0], cal.days_in_matchup(9)[-1])] == [
        "2026-12-14",
        "2026-12-20",
    ]
    assert len(cal.days_in_matchup(1)) == 6
    assert len(cal.days_in_matchup(14)) == 14
    assert cal.period_of(cal.date_of(60)) == 60
    with pytest.raises(ValueError, match="not on this league"):
        cal.days_in_matchup(99)


def test_calendar_needs_a_schedule():
    with pytest.raises(ValueError, match="not published"):
        SeasonCalendar.from_schedule({}, {}, 160)


# --- projection -----------------------------------------------------------


def test_only_starters_with_games_count():
    starter, benched, idle = outlook(1, 3), outlook(2, 2), outlook(3, 5, games=[])
    result = project_team([starter, benched, idle], {"UT": 1}, range(1, 4))
    assert result.starts == {1: 3}
    assert result.games == {1: 3, 2: 3}
    assert category_totals(result.mean)["REB"] == pytest.approx(5 * sum(play_probabilities(0, 3)))


def test_injured_player_counts_only_after_return():
    result = project_team([outlook(1, available_from=5)], {"UT": 1}, range(1, 8))
    assert result.starts == {1: 3}


def test_recently_hurt_player_is_discounted():
    def rebounds(missed):
        return project_team([outlook(1, missed_games=missed)], {"UT": 1}, range(1, 4)).mean["REB"]

    assert rebounds(0) > rebounds(1) > rebounds(5)


def test_absences_come_in_streaks():
    healthy, hurt = play_probabilities(0, 40), play_probabilities(1, 40)
    assert healthy[0] == PLAY_PROB_AFTER_MISSING[0]
    assert hurt[0] == PLAY_PROB_AFTER_MISSING[1]
    assert healthy[0] > healthy[10] > healthy[39]  # new injuries pile up over a season
    assert healthy[39] == pytest.approx(hurt[39], abs=0.01)  # today's status stops mattering


def test_games_played_moments_match_a_simulation():
    rng, days, starts = random.Random(3), list(range(1, 7)), {1, 2, 4, 6}  # noqa: S311
    results = []
    for _ in range(20000):
        missed, played = 1, 0
        for day in days:
            plays = rng.random() < PLAY_PROB_AFTER_MISSING[missed]
            missed = 0 if plays else missed + 1
            played += plays and day in starts
        results.append(played)
    mean, variance = games_played_moments(days, starts, 1)
    assert mean == pytest.approx(statistics.fmean(results), abs=0.03)
    assert variance == pytest.approx(statistics.pvariance(results), abs=0.05)


def test_luck_evens_out_over_time_but_misjudged_players_do_not():
    week = project_team([outlook(1)], {"UT": 1}, range(1, 8))
    double = week.scaled(2)
    assert double.luck["REB"]["REB"] == pytest.approx(2 * week.luck["REB"]["REB"])
    assert double.misjudged["REB"]["REB"] == pytest.approx(4 * week.misjudged["REB"]["REB"])


def test_pickups_add_production_and_uncertainty():
    week = project_team([outlook(1)], {"UT": 1}, range(1, 8))
    boosted = week.with_pickups(7)
    assert boosted.mean["REB"] > week.mean["REB"]
    assert boosted.covariance("REB", "REB") > week.covariance("REB", "REB")
    assert week.with_pickups(0) == week


def test_more_can_go_wrong_with_more_days_left():
    week = project_team([outlook(1)], {"UT": 1}, range(1, 8))

    def added_doubt(days):
        return week.with_pickups(days).covariance("REB", "AST") - week.covariance("REB", "AST")

    assert added_doubt(6) == pytest.approx(4 * added_doubt(3))
    assert added_doubt(14) == pytest.approx(added_doubt(7))  # a long matchup is capped at a week


def test_components_rebuild_points():
    stats = {
        "PTS": 20,
        "FGM": 7,
        "FGA": 15,
        "3PM": 2,
        "FTM": 4,
        "FTA": 5,
        "REB": 1,
        "AST": 1,
        "STL": 1,
        "BLK": 1,
        "TO": 1,
    }
    totals = category_totals(to_components(stats))
    assert totals["PTS"] == 20
    assert totals["FG%"] == pytest.approx(7 / 15)
    assert to_components({"PTS": 20}) is None


# --- simulation -----------------------------------------------------------


def odds(a, b, banked_a=None, banked_b=None):
    slots, days = {"UT": 1}, range(1, 8)
    return matchup_odds(
        sample_weeks(project_team([a], slots, days), "a", banked_a or {}, 1500),
        sample_weeks(project_team([b], slots, days), "b", banked_b or {}, 1500),
        CATEGORIES,
    )


def test_even_matchup_is_a_coin_flip_and_probabilities_are_complementary():
    forward, backward = odds(outlook(1), outlook(2)), odds(outlook(2), outlook(1))
    assert forward.win_share == pytest.approx(0.5, abs=0.05)
    assert forward.win_share + backward.win_share == pytest.approx(1, abs=0.05)


def test_fewer_turnovers_win_the_category():
    result = odds(outlook(1, scale=1.5), outlook(2, scale=0.7))
    assert result.category_win["PTS"] > 0.9
    assert result.category_win["TO"] < 0.2


def test_banked_lead_carries_over():
    assert odds(outlook(1), outlook(2), {"PTS": 500}).category_win["PTS"] == 1.0


def test_finished_week_is_decided_by_the_score():
    none = project_team([], {"UT": 1}, [])
    lead, trail = dict.fromkeys(CATEGORIES, 2.0) | {"TO": 1.0}, dict.fromkeys(CATEGORIES, 1.0) | {"TO": 2.0}
    result = matchup_odds(sample_weeks(none, "a", lead, 5), sample_weeks(none, "b", trail, 5), ("PTS", "TO"))
    assert (result.win, result.expected_categories) == (1.0, 2.0)


def test_sampling_matches_projection():
    projection = project_team([outlook(1)], {"UT": 1}, range(1, 8))
    samples = sample_weeks(projection, "x")
    for cat in ("PTS", "REB"):
        average = sum(s[cat] for s in samples) / len(samples)
        assert average == pytest.approx(category_totals(projection.mean)[cat], rel=0.03)
    assert set(projection.mean) == set(COMPONENTS)


def test_samples_reproduce_the_spread_and_the_links_between_stats():
    projection = project_team([outlook(1), outlook(2)], {"UT": 2}, range(1, 8))
    samples = sample_weeks(projection, "x")
    rebounds, assists = [s["REB"] for s in samples], [s["AST"] for s in samples]
    assert statistics.pvariance(rebounds) == pytest.approx(projection.covariance("REB", "REB"), rel=0.1)
    assert statistics.covariance(rebounds, assists) == pytest.approx(
        projection.covariance("REB", "AST"), rel=0.2
    )


# --- valuation ------------------------------------------------------------


def test_z_scores_flip_turnovers_and_weight_percentages_by_volume():
    base = Baseline.from_population([stat_line(), stat_line(1.5), stat_line(0.5)])
    assert base.z(stat_line(TO=0.0))["TO"] > 0
    low = base.z(stat_line(FGM=0.9, FGA=1.0))["FG%"]
    high = base.z(stat_line(FGM=13.5, FGA=15.0))["FG%"]
    assert high > low


def test_tiny_samples_fall_back_to_projection():
    assert projection_rates(make_player(1, gp=1, PTS=99.0), "season")[1] == "projected"
    assert projection_rates(make_player(1, gp=20), "season")[1] == "season"


def test_blend_leans_on_the_projection_until_games_pile_up():
    def points(gp):
        return per_game(make_player(1, gp=gp, PTS=30.0), "blend")["PTS"]  # projected for 15

    assert 15 < points(2) < points(20) < points(70) < 30


def test_blend_moves_toward_recent_form():
    player = make_player(1, gp=30)
    before = per_game(player, "blend")["PTS"]
    recent = {"avg": stat_line(PTS=30.0), "total": {"GP": 10}}
    player.stats["2027_last_30"] = recent
    same_minutes = before / 15  # the blend also adjusts for expected minutes
    assert per_game(player, "blend")["PTS"] == pytest.approx(0.7 * before + 0.3 * 30 * same_minutes)
    recent["total"]["GP"] = 1  # one game is not a trend
    assert per_game(player, "blend")["PTS"] == before


def with_window(player, window, minutes, games):
    player.stats[f"2027_{window}"] = {"avg": stat_line(minutes / 30), "total": {"GP": games}}
    return player


def test_blend_follows_a_new_role_without_chasing_one_week():
    usual = per_game(make_player(1), "blend")
    grown = per_game(with_window(make_player(1), "last_7", 38, 3), "blend")
    assert usual["MIN"] + 1 < grown["MIN"] < 34
    assert grown["REB"] / usual["REB"] == pytest.approx(
        grown["MIN"] / usual["MIN"]
    )  # same player, more minutes
    shrunk = per_game(with_window(make_player(1), "last_7", 15, 3), "blend")
    assert shrunk["MIN"] < usual["MIN"] - 1


def test_blend_ignores_windows_without_minutes_and_tiny_seasons():
    """ESPN lists a game with zero minutes for some players who sat out."""
    usual = per_game(make_player(1), "blend")
    assert per_game(with_window(make_player(1), "last_7", 0, 1), "blend") == usual
    few = per_game(make_player(1, gp=3), "blend")
    assert per_game(with_window(make_player(1, gp=3), "last_7", 40, 3), "blend") == few


@pytest.mark.parametrize("seed", ["a", "b", "c"])
def test_range_is_centered_on_the_win_probability(seed):
    a, b = (project_team([outlook(pid, scale=s)], {"UT": 1}, range(1, 8)) for pid, s in ((1, 1.1), (2, 1.0)))
    win = matchup_odds(sample_weeks(a, "a"), sample_weeks(b, "b"), CATEGORIES).win
    low, high = win_probability_range(a, b, {}, {}, CATEGORIES, seed)
    assert (low + high) / 2 == pytest.approx(win, abs=0.06)


def test_range_collapses_once_the_week_is_over():
    none = project_team([], {"UT": 1}, [])
    lead, trail = dict.fromkeys(CATEGORIES, 2.0), dict.fromkeys(CATEGORIES, 1.0)
    assert win_probability_range(none, none, lead, trail, CATEGORIES, "x") == (1.0, 1.0)


def test_todays_injury_fades_by_a_later_matchup():
    hurt, healthy = (outlook(1, missed_games=m, games=range(1, 40)) for m in (1, 0))
    this_week, later = range(1, 8), range(30, 37)

    def gap(days):
        return (
            1
            - project_team([hurt], {"UT": 1}, days).mean["REB"]
            / (project_team([healthy], {"UT": 1}, days).mean["REB"])
        )

    assert gap(this_week) > 0.1
    assert gap(later) < gap(this_week) / 4  # some injuries do last a month


def test_long_matchups_keep_streaks_that_span_weeks():
    days = list(range(1, 15))
    _, whole = games_played_moments(days, days, 0)
    _, split = games_played_moments(days, days, 0, separate_weeks=True)
    assert whole > split
