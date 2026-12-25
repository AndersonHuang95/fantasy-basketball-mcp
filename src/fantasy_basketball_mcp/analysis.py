"""Use cases behind the weekly tools, and the helpers that pickups and trades share."""

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .availability import ReturnDates, activate, describe_doubts, find_doubts, with_dates
from .confidence import describe_confidence
from .constants import StatWindow
from .espn import LeagueData
from .espn_types import CategoryScores, EspnPlayer, EspnTeam
from .outlook import OutlookBuilder, OutlookNote, parse_return_dates
from .plain import TABLE_KEY, category_table, chance_in_words
from .projection import PlayerOutlook, TeamProjection, project_team
from .scores import MatchupScore, fetch_score
from .season import MatchupPeriod, ScoringPeriod, day_range, days_after, now_eastern
from .simulation import (
    category_totals,
    matchup_odds,
    sample_weeks,
    win_probability_range,
    with_shot_volume,
)
from .strategy import describe
from .valuation import build_baseline

PROFILE_DAYS = 7


def require_category_league(data: LeagueData) -> None:
    scoring = data.league.settings.scoring_type or ""
    if "CATEGOR" not in scoring.upper():
        raise ValueError(
            f"This analysis needs a head-to-head category league; this one is {scoring or 'unknown'}."
        )


def scores_each_category(data: LeagueData) -> bool:
    """Whether every category won counts in the standings, rather than one win or loss per matchup."""
    return "MOST" not in (data.league.settings.scoring_type or "").upper()


def may_punt(data: LeagueData, matchup_period: MatchupPeriod) -> bool:
    """A loss can only be written off in the regular season."""
    return matchup_period <= data.league.settings.reg_season_count


def make_builder(
    data: LeagueData,
    window: StatWindow,
    return_dates: Mapping[str, str] | None = None,
    extra_players: Sequence[EspnPlayer] = (),
    now: dt.datetime | None = None,
) -> OutlookBuilder:
    rostered = [p for team in data.league.teams for p in team.roster]
    names = [p.name for p in (*rostered, *extra_players)]
    return OutlookBuilder(
        data=data,
        baseline=build_baseline(rostered, window, data.categories),
        window=window,
        now=now or now_eastern(),
        return_dates=parse_return_dates(return_dates, names),
    )


def round_totals(totals: Mapping[str, float], categories: Sequence[str]) -> dict[str, float]:
    return {c: round(totals[c], 3 if c.endswith("%") else 1) for c in categories}


def notes_by_name(notes: Sequence[OutlookNote]) -> dict[str, str]:
    return {n.name: n.note for n in notes}


def active_players(players: Sequence[PlayerOutlook]) -> tuple[PlayerOutlook, ...]:
    """Players who can start without a roster move."""
    return tuple(p for p in players if not p.on_ir)


# --------------------------------------------------------------------------- #
# Category profile                                                            #
# --------------------------------------------------------------------------- #


def category_profile(data: LeagueData, team_id: int, builder: OutlookBuilder) -> dict[str, Any]:
    """A team's projected next seven days, ranked against the rest of the league."""
    periods = day_range(builder.today, days_after(builder.today, PROFILE_DAYS - 1))
    totals = {}
    assumptions: dict[str, str] = {}
    for team in data.league.teams:
        players, notes = builder.build_all(team.roster)
        if team.team_id == team_id:
            assumptions = notes_by_name(notes)
        totals[team.team_id] = category_totals(
            project_team(active_players(players), data.slot_counts, periods).mean
        )
    mine = totals[team_id]

    def rank(cat: str) -> int:
        better = (t[cat] < mine[cat] if cat == "TO" else t[cat] > mine[cat] for t in totals.values())
        return 1 + sum(better)

    return {
        "basis": (
            f"Projected production from the best legal daily lineup over the next {PROFILE_DAYS} days. "
            f"Rank 1 is best of {len(totals)} teams (for TO, fewest)."
        ),
        "categories": {
            c: {"projected": v, "league_rank": rank(c)}
            for c, v in round_totals(mine, data.categories).items()
        },
        "assumptions": assumptions,
    }


# --------------------------------------------------------------------------- #
# Weekly matchup                                                              #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TeamForecast:
    """One side of a matchup: what is banked, what is still to come, and how to report it."""

    team_id: int
    roster: Sequence[EspnPlayer]
    players: tuple[PlayerOutlook, ...]
    so_far: Mapping[str, float]
    projection: TeamProjection
    report: Mapping[str, Any]
    guesses: tuple[str, ...]


def _scores(cats: CategoryScores) -> dict[str, float]:
    return {c: float(v["score"]) for c, v in cats.items() if v.get("score") is not None}


def as_of(data: LeagueData, score: MatchupScore) -> dict[str, str]:
    """When the league and the score were fetched. The score is never cached."""
    return {
        **data.as_of(),
        "score": score.fetched_at.isoformat(timespec="seconds"),
        **({"score_note": score.note} if score.note else {}),
    }


@dataclass(frozen=True)
class MatchupSides:
    """Both teams' forecasts for the days left in a matchup."""

    matchup_period: MatchupPeriod
    all_periods: tuple[ScoringPeriod, ...]
    periods: tuple[ScoringPeriod, ...]  # today onward
    mine: TeamForecast
    theirs: TeamForecast
    as_of: Mapping[str, str]


def forecast_sides(
    data: LeagueData, team: EspnTeam, matchup_period: MatchupPeriod | None, builder: OutlookBuilder
) -> MatchupSides:
    current = data.league.currentMatchupPeriod
    matchup_period = matchup_period or current
    if matchup_period < current:
        raise ValueError(f"Matchup {matchup_period} is already over; use get_matchup for its final score.")
    all_periods = data.calendar.days_in_matchup(matchup_period)
    periods = tuple(p for p in all_periods if p >= builder.today)
    score = fetch_score(data.league, team.team_id, matchup_period)
    if score.opponent is None:
        raise ValueError("That team has a bye in this matchup period.")
    return MatchupSides(
        matchup_period,
        all_periods,
        periods,
        _forecast_team(data, team, _scores(score.mine), periods, builder),
        _forecast_team(data, score.opponent, _scores(score.theirs), periods, builder),
        as_of(data, score),
    )


def _forecast_team(
    data: LeagueData,
    team: EspnTeam,
    banked: Mapping[str, float],
    periods: Sequence[ScoringPeriod],
    builder: OutlookBuilder,
) -> TeamForecast:
    players, notes = builder.build_all(team.roster)
    projection = _project(data, players, periods)
    so_far, estimated = with_shot_volume(banked, _roster_rates(players))
    report = {
        "team_id": team.team_id,
        "name": team.team_name,
        "projected_final": round_totals(category_totals(projection.mean, so_far), data.categories),
        "player_games": _player_games(players, projection),
        "shot_volume_estimated": estimated,
        "assumptions": notes_by_name(notes),
    }
    # A guess only matters if that player could still play in this matchup.
    in_play = {p.name for p in active_players(players) if p.game_periods & set(periods)}
    guesses = [f"{n.name}'s status" for n in notes if n.is_guess and n.name in in_play]
    if estimated:
        guesses.append(f"{team.team_name}'s shot attempts so far")
    return TeamForecast(team.team_id, team.roster, players, so_far, projection, report, tuple(guesses))


def _project(
    data: LeagueData, players: Sequence[PlayerOutlook], periods: Sequence[ScoringPeriod]
) -> TeamProjection:
    return project_team(active_players(players), data.slot_counts, periods).with_pickups(len(periods))


def _win_chance(
    data: LeagueData,
    sides: MatchupSides,
    builder: OutlookBuilder,
    dates: ReturnDates,
    activated: Collection[int],
) -> float:
    """The headline number again, with some players' return dates changed or taken off injured reserve."""
    changed = with_dates(builder, dates)
    samples = [
        sample_weeks(
            _project(
                data,
                activate(changed.build_all(side.roster)[0], activated, data.roster_spots),
                sides.periods,
            ),
            f"team-{side.team_id}",
            side.so_far,
        )
        for side in (sides.mine, sides.theirs)
    ]
    return matchup_odds(samples[0], samples[1], data.categories).win


def forecast_matchup(
    data: LeagueData,
    team: EspnTeam,
    matchup_period: MatchupPeriod | None,
    window: StatWindow,
    return_dates: Mapping[str, str] | None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    builder = make_builder(data, window, return_dates, now=now)
    sides = forecast_sides(data, team, matchup_period, builder)
    mine, theirs = sides.mine, sides.theirs
    odds = matchup_odds(
        sample_weeks(mine.projection, f"team-{mine.team_id}", mine.so_far),
        sample_weeks(theirs.projection, f"team-{theirs.team_id}", theirs.so_far),
        data.categories,
    )
    low, high = win_probability_range(
        mine.projection,
        theirs.projection,
        mine.so_far,
        theirs.so_far,
        data.categories,
        seed=f"range-{mine.team_id}-{theirs.team_id}",
    )
    # Two separate estimates, so keep the headline number inside its own range.
    low, high = min(low, odds.win), max(high, odds.win)

    def win_chance(dates: ReturnDates, activated: Collection[int]) -> float:
        return _win_chance(data, sides, builder, dates, activated)

    doubts = find_doubts(builder, {"mine": mine.roster, "opponent": theirs.roster}, sides.periods, win_chance)
    guesses = (*mine.guesses, *theirs.guesses, *(f"whether {d.name} plays" for d in doubts if d.is_big))
    confidence = describe_confidence(low, high, guesses)
    swings = [(d.name, d.if_plays, d.if_out) for d in doubts if d.is_big]
    return {
        "as_of": sides.as_of,
        "in_words": chance_in_words(odds.win, low, high, confidence["level"], swings),
        "matchup_period": sides.matchup_period,
        "dates": {
            "start": str(data.calendar.date_of(sides.all_periods[0])),
            "end": str(data.calendar.date_of(sides.all_periods[-1])),
        },
        "days_remaining": len(sides.periods),
        "win_probability": round(odds.win, 3),
        "win_probability_range": [round(low, 3), round(high, 3)],
        "confidence": confidence,
        "availability": describe_doubts(doubts, win_chance),
        "tie_probability": round(odds.tie, 3),
        "expected_categories_won": round(odds.expected_categories, 1),
        "category_win_probability": {c: round(odds.category_win[c], 3) for c in data.categories},
        "category_table": category_table(
            mine.report["projected_final"],
            theirs.report["projected_final"],
            odds.category_win,
            data.categories,
        ),
        "category_table_key": TABLE_KEY,
        "strategy": describe(
            odds,
            data.categories,
            may_punt=may_punt(data, sides.matchup_period),
            each_category=scores_each_category(data),
        ),
        "moves": data.move_summary(team.team_id, sides.matchup_period),
        "my_team": mine.report,
        "opponent": theirs.report,
        "unsupported_categories": list(data.unsupported_categories),
    }


def _roster_rates(players: Sequence[PlayerOutlook]) -> dict[str, float]:
    """Combined per-game points and shot attempts."""

    def total(*components: str) -> float:
        return sum(p.components[c] for p in players for c in components)

    return {
        "PTS": 2 * total("2PM") + 3 * total("3PM") + total("FTM"),
        "FGA": total("2PM", "3PM", "FGMISS"),
        "FTA": total("FTM", "FTMISS"),
    }


def _player_games(players: Sequence[PlayerOutlook], projection: TeamProjection) -> list[dict[str, Any]]:
    """Games vs starts; a gap means production stuck on the bench."""
    return [
        {
            "name": p.name,
            "games": projection.games.get(p.player_id, 0),
            "starts": projection.starts.get(p.player_id, 0),
            **({"on_ir": True} if p.on_ir else {}),
        }
        for p in sorted(players, key=lambda p: p.value, reverse=True)
    ]
