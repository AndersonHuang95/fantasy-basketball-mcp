"""The pickup study must add and remove exactly what the manager did."""

from dataclasses import replace

import pytest

import real_pickups as study
from conftest import stat_line
from history import IR_SLOT, STAT_IDS, League, Player

START, BENCH = 11, 12
ME, RIVAL = 1, 2
DAYS = [2, 3, 4]


def days(*rosters):
    """My roster on days 1, 2, 3 and 4, against a rival who owns player 90 unless traded."""
    owned = [{p for p, _ in roster} for roster in rosters]
    return {
        day: {ME: list(roster), RIVAL: [(90, START)] if 90 not in mine else [(10, START)]}
        for day, (roster, mine) in enumerate(zip(rosters, owned, strict=True), start=1)
    }


@pytest.fixture
def season(monkeypatch):
    """Two starting spots. Everyone plays daily, and higher ids score more."""

    def build(*rosters):
        past = League({START: 2}, ("PTS",), {1: DAYS}, [], days(*rosters))
        logs = {
            pid: Player(frozenset({START}), None, {d: stat_line(PTS=float(pid)) for d in range(1, 9)})
            for pid in (10, 11, 20, 21, 22, 90)
        }
        monkeypatch.setattr(study, "league", lambda _: past)
        monkeypatch.setattr(study, "players", lambda _: logs)
        monkeypatch.setattr(study, "rating", lambda _season, pid, _today: float(pid))
        monkeypatch.setattr(study, "active_spots", lambda _: 2)
        return past

    return build


def lineup(*pids, slot=START):
    return [(p, slot) for p in pids]


def points(changes, start, keep):
    return study.play_week(2026, ME, DAYS, start, changes, keep)[0]["PTS"]


def test_each_pickup_takes_the_spot_of_the_player_dropped_for_it(season):
    season(lineup(10, 11), lineup(20, 11), lineup(20, 11), lineup(20, 21))
    start, changes = study.roster_changes(2026, ME, DAYS)
    assert start == {10, 11}
    assert [(c.day, c.add, c.drop) for c in changes] == [(2, 20, 10), (4, 21, 11)]
    assert points(changes, start, 0) == 3 * (10 + 11)
    assert points(changes, start, 1) == 3 * (20 + 11)
    assert points(changes, start, 2) == 2 * (20 + 11) + (20 + 21)


def test_a_drop_waits_for_a_later_pickup(season):
    season(lineup(10, 11), lineup(11), lineup(11, 20), lineup(11, 20))
    _, changes = study.roster_changes(2026, ME, DAYS)
    assert [(c.day, c.add, c.drop) for c in changes] == [(3, 20, 10)]


def test_trades_are_not_pickups(season):
    season(lineup(10, 11), lineup(90, 11), lineup(90, 11), lineup(90, 11))
    start, changes = study.roster_changes(2026, ME, DAYS)
    assert not any(c.is_pickup for c in changes)
    assert points(changes, start, 0) == 3 * (90 + 11)  # the trade stays either way


def test_a_game_already_under_way_does_not_count(season):
    """Someone added after tip-off sits on the bench that day, however well they played."""
    season(lineup(10, 11), [(20, BENCH), (11, START)], lineup(20, 11), lineup(20, 11))
    start, changes = study.roster_changes(2026, ME, DAYS)
    assert points(changes, start, 1) == 11 + 2 * (20 + 11)


def test_injured_reserve_never_scores(season):
    injured = [(10, IR_SLOT), (11, START)]
    season(injured, injured, injured, injured)
    start, changes = study.roster_changes(2026, ME, DAYS)
    assert points(changes, start, 0) == 3 * 11


def test_the_rule_copies_the_moves_but_not_the_choices(season, monkeypatch):
    season(lineup(10, 11), lineup(20, 11), lineup(21, 11), lineup(21, 11))
    monkeypatch.setattr(study, "best_available", lambda *_: (22, 90))
    _, changes = study.roster_changes(2026, ME, DAYS)
    ruled = study.follow_the_rule(2026, changes, DAYS[-1])
    # The second move dropped the first pickup, so here it drops the rule's version of him.
    assert [(c.day, c.add, c.drop) for c in ruled] == [(2, 22, 10), (3, 90, 22)]


def test_players_are_compared_over_the_rest_of_the_season(season, monkeypatch):
    season(lineup(10, 11), lineup(20, 11), lineup(20, 11), lineup(20, 11))

    class Points:
        def total(self, rates):
            return rates["PTS"]

    monkeypatch.setattr(study, "league_baseline_for", lambda *_: Points())
    _, changes = study.roster_changes(2026, ME, DAYS)
    assert study.later_ratings(2026, changes, 2) == ((20.0, 10.0),)
    assert study.later_ratings(2026, [replace(changes[0], day=8)], 2) == ()  # too few games to judge


def test_every_stat_is_available_for_rating():
    assert set(stat_line()) == set(STAT_IDS)
