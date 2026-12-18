"""Use cases behind the decision tools: projections, matchups and trades."""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .confidence import describe_confidence
from .constants import REPLACEMENT_POOL_SIZE, REPLACEMENT_SAMPLE, StatWindow
from .espn import LeagueData
from .espn_types import CategoryScores, EspnLeague, EspnPlayer, EspnTeam
from .outlook import OutlookBuilder, OutlookNote, now_eastern, parse_return_dates
from .projection import PlayerOutlook, TeamProjection, project_team
from .season import MatchupPeriod, day_range, days_after
from .simulation import (
    MatchupOdds,
    category_totals,
    matchup_odds,
    sample_weeks,
    win_probability_range,
    with_shot_volume,
)
from .trade import SideResult, evaluate_two_sided, verdict
from .valuation import build_baseline

PROFILE_DAYS = 7
WAIVERS_UNKNOWN = "ESPN's waiver status was unavailable, so any free agent named here may be on waivers."


def require_category_league(data: LeagueData) -> None:
    scoring = data.league.settings.scoring_type or ""
    if "CATEGOR" not in scoring.upper():
        raise ValueError(
            f"This analysis needs a head-to-head category league; this one is {scoring or 'unknown'}."
        )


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


def _round_totals(totals: Mapping[str, float], categories: Sequence[str]) -> dict[str, float]:
    return {c: round(totals[c], 3 if c.endswith("%") else 1) for c in categories}


def _notes(notes: Sequence[OutlookNote]) -> dict[str, str]:
    return {n.name: n.note for n in notes}


def _active(players: Sequence[PlayerOutlook]) -> tuple[PlayerOutlook, ...]:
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
            assumptions = _notes(notes)
        totals[team.team_id] = category_totals(project_team(_active(players), data.slot_counts, periods).mean)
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
            for c, v in _round_totals(mine, data.categories).items()
        },
        "assumptions": assumptions,
    }


# --------------------------------------------------------------------------- #
# Weekly matchup                                                              #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TeamForecast:
    """One side of a matchup: what is banked, what is still to come, and how to report it."""

    so_far: Mapping[str, float]
    projection: TeamProjection
    report: Mapping[str, Any]
    guesses: tuple[str, ...]


@dataclass(frozen=True)
class MatchupScore:
    """The opponent, and the category totals each side has already scored."""

    opponent: EspnTeam
    mine: Mapping[str, float]
    theirs: Mapping[str, float]


def find_matchup(data: LeagueData, team_id: int, matchup_period: MatchupPeriod) -> MatchupScore:
    for m in data.league.scoreboard(matchup_period):
        home = getattr(m.home_team, "team_id", m.home_team)
        away = getattr(m.away_team, "team_id", m.away_team)
        if team_id not in (home, away):
            continue
        is_home = home == team_id
        opponent = m.away_team if is_home else m.home_team
        if isinstance(opponent, int):
            raise ValueError("That team has a bye in this matchup period.")
        mine, theirs = (
            (m.home_team_cats, m.away_team_cats) if is_home else (m.away_team_cats, m.home_team_cats)
        )
        return MatchupScore(opponent, _scores(mine), _scores(theirs))
    raise ValueError("No matchup found for that team and period (bye week or schedule not published).")


def _scores(cats: CategoryScores | None) -> dict[str, float]:
    return {c: float(v["score"]) for c, v in (cats or {}).items() if v.get("score") is not None}


def forecast_matchup(
    data: LeagueData,
    team: EspnTeam,
    matchup_period: MatchupPeriod | None,
    window: StatWindow,
    return_dates: Mapping[str, str] | None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    current = data.league.currentMatchupPeriod
    matchup_period = matchup_period or current
    if matchup_period < current:
        raise ValueError(f"Matchup {matchup_period} is already over; use get_matchup for its final score.")

    builder = make_builder(data, window, return_dates, now=now)
    all_periods = data.calendar.days_in_matchup(matchup_period)
    periods = [p for p in all_periods if p >= builder.today]
    score = find_matchup(data, team.team_id, matchup_period)
    banked = {team.team_id: score.mine, score.opponent.team_id: score.theirs}

    def side(t: EspnTeam) -> TeamForecast:
        players, notes = builder.build_all(t.roster)
        projection = project_team(_active(players), data.slot_counts, periods).with_pickups(len(periods))
        so_far, estimated = with_shot_volume(banked[t.team_id], _roster_rates(players))
        report = {
            "team_id": t.team_id,
            "name": t.team_name,
            "projected_final": _round_totals(category_totals(projection.mean, so_far), data.categories),
            "player_games": _player_games(players, projection),
            "shot_volume_estimated": estimated,
            "assumptions": _notes(notes),
        }
        # A guess only matters if that player could still play in this matchup.
        in_play = {p.name for p in _active(players) if p.game_periods & set(periods)}
        guesses = [f"{n.name}'s status" for n in notes if n.is_guess and n.name in in_play]
        if estimated:
            guesses.append(f"{t.team_name}'s shot attempts so far")
        return TeamForecast(so_far, projection, report, tuple(guesses))

    mine, theirs = side(team), side(score.opponent)
    odds = matchup_odds(
        sample_weeks(mine.projection, f"team-{team.team_id}", mine.so_far),
        sample_weeks(theirs.projection, f"team-{score.opponent.team_id}", theirs.so_far),
        data.categories,
    )
    low, high = win_probability_range(
        mine.projection,
        theirs.projection,
        mine.so_far,
        theirs.so_far,
        data.categories,
        seed=f"range-{team.team_id}-{score.opponent.team_id}",
    )
    # Two separate estimates, so keep the headline number inside its own range.
    low, high = min(low, odds.win), max(high, odds.win)
    return {
        "matchup_period": matchup_period,
        "dates": {
            "start": str(data.calendar.date_of(all_periods[0])),
            "end": str(data.calendar.date_of(all_periods[-1])),
        },
        "days_remaining": len(periods),
        "win_probability": round(odds.win, 3),
        "win_probability_range": [round(low, 3), round(high, 3)],
        "confidence": describe_confidence(low, high, (*mine.guesses, *theirs.guesses)),
        "tie_probability": round(odds.tie, 3),
        "expected_categories_won": round(odds.expected_categories, 1),
        "category_win_probability": {c: round(odds.category_win[c], 3) for c in data.categories},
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


# --------------------------------------------------------------------------- #
# Pickups                                                                     #
# --------------------------------------------------------------------------- #


def pickup_status(player: EspnPlayer, builder: OutlookBuilder) -> dict[str, Any]:
    """Whether a player can be added now, and how many games they could play this matchup."""
    data = builder.data
    outlook, _ = builder.build(player)
    try:
        days = data.calendar.days_in_matchup(data.league.currentMatchupPeriod)
    except ValueError:  # the season is over
        days = ()
    games: int | None = sum(outlook.can_play(d) for d in days)
    waiver = (data.waivers or {}).get(player.playerId)
    if waiver is None:
        return {"usable_games_this_matchup": games}
    if waiver.clears_at is None:
        return {
            "usable_games_this_matchup": None,
            "waivers": {"clears": None, "caveat": "On waivers; ESPN gave no clear date. Check ESPN first."},
        }
    caveat = f"On waivers until {waiver.clears_at:%a %b %d, %I:%M %p} ET. Needs a claim, which another team may win."
    if not games:
        caveat += " Cannot help in this matchup."
    return {
        "usable_games_this_matchup": games,
        "waivers": {"clears": waiver.clears_at.isoformat(), "caveat": caveat},
    }


# --------------------------------------------------------------------------- #
# Trades                                                                      #
# --------------------------------------------------------------------------- #


def find_rostered(league: EspnLeague, query: str) -> tuple[EspnTeam, EspnPlayer]:
    """``(team, player)`` by exact name, then by unique partial match."""
    needle = query.strip().casefold()
    pairs = [(t, p) for t in league.teams for p in t.roster]
    matches = [(t, p) for t, p in pairs if p.name.casefold() == needle] or [
        (t, p) for t, p in pairs if needle and needle in p.name.casefold()
    ]
    if not matches:
        raise ValueError(f"No rostered player matches {query!r}. Free agents cannot be traded.")
    if len(matches) > 1:
        options = ", ".join(f"{p.name} ({t.team_name})" for t, p in matches)
        raise ValueError(f"{query!r} is ambiguous: {options}. Use the full name.")
    return matches[0]


def _resolve_trade(
    league: EspnLeague, team: EspnTeam, give: Sequence[str], receive: Sequence[str]
) -> tuple[EspnTeam, list[EspnPlayer], list[EspnPlayer]]:
    giving = [find_rostered(league, q) for q in give]
    for owner, player in giving:
        if owner.team_id != team.team_id:
            raise ValueError(f"{player.name} is on {owner.team_name}, not {team.team_name}.")
    receiving = [find_rostered(league, q) for q in receive]
    partners = {owner.team_id: owner for owner, _ in receiving}
    if team.team_id in partners:
        raise ValueError("One of the players to receive is already on this team.")
    if len(partners) > 1:
        names = ", ".join(o.team_name for o in partners.values())
        raise ValueError(f"A trade has one partner, but these players are on: {names}.")
    outgoing, incoming = [p for _, p in giving], [p for _, p in receiving]
    for group in (outgoing, incoming):
        if len({p.playerId for p in group}) != len(group):
            raise ValueError("The same player is listed twice.")
    return next(iter(partners.values())), outgoing, incoming


def analyze_trade(
    data: LeagueData,
    team: EspnTeam,
    give: Sequence[str],
    receive: Sequence[str],
    window: StatWindow,
    return_dates: Mapping[str, str] | None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    league = data.league
    partner, outgoing, incoming = _resolve_trade(league, team, give, receive)
    free_agents = league.free_agents(size=REPLACEMENT_POOL_SIZE)
    builder = make_builder(data, window, return_dates, free_agents, now)

    rosters: dict[int, tuple[PlayerOutlook, ...]] = {}
    notes: dict[str, str] = {}
    for t in league.teams:
        rosters[t.team_id], team_notes = builder.build_all(t.roster)
        if t.team_id in (team.team_id, partner.team_id):
            notes |= _notes(team_notes)
    by_id = {p.player_id: p for roster in rosters.values() for p in roster}
    for player in (*outgoing, *incoming):
        if not any(by_id[player.playerId].components.values()):
            raise ValueError(f"No stats for {player.name}; try stat_window='season' or 'projected'.")

    # Only healthy players who can be added today are realistic pickups for an empty
    # spot; a waiver claim can lose to another team.
    pool = [
        o
        for o, _ in map(builder.build, (p for p in free_agents if p.playerId not in (data.waivers or {})))
        if o.available_from <= builder.today and not o.missed_games
    ]
    pool = [replace(p, on_ir=False) for p in pool]
    best = sorted((p.value for p in pool), reverse=True)[:REPLACEMENT_SAMPLE]
    replacement = sum(best) / len(best) if best else 0.0

    periods = day_range(days_after(builder.today, 1), league.finalScoringPeriod)
    mine, theirs = evaluate_two_sided(
        rosters=rosters,
        my_id=team.team_id,
        partner_id=partner.team_id,
        give=[by_id[p.playerId] for p in outgoing],
        receive=[by_id[p.playerId] for p in incoming],
        free_agents=pool,
        slot_counts=data.slot_counts,
        roster_spots=data.roster_spots,
        periods=periods,
        categories=data.categories,
    )

    def describe(player: EspnPlayer) -> dict[str, Any]:
        outlook = by_id[player.playerId]
        return {
            "name": player.name,
            "injury_status": player.injuryStatus,
            "z_total": round(outlook.value, 2),
            "value_over_replacement": round(outlook.value - replacement, 2),
        }

    traded = {p.name for p in (*outgoing, *incoming)}
    affected = traded | {p.name for s in (mine, theirs) for p in (*s.dropped, *s.added)}
    return {
        "verdict": verdict(mine, theirs),
        "basis": (
            "Average chance of winning a typical week against every team outside the deal, from tomorrow to the "
            "end of the season, with the best legal daily lineup. Ties count as half a win."
            + ("" if data.waivers is not None else f" {WAIVERS_UNKNOWN}")
        ),
        "stat_window": window,
        "my_team": {"name": team.team_name, **_side_report(mine, data.categories)},
        "partner": {
            "team_id": partner.team_id,
            "name": partner.team_name,
            **_side_report(theirs, data.categories),
        },
        "give": [describe(p) for p in outgoing],
        "receive": [describe(p) for p in incoming],
        "replacement_level_z": round(replacement, 2),
        "assumptions": {name: note for name, note in notes.items() if name in affected},
        "other_injury_assumptions": {name: note for name, note in notes.items() if name not in affected},
        "unsupported_categories": list(data.unsupported_categories),
    }


def _side_report(side: SideResult, categories: Sequence[str]) -> dict[str, Any]:
    def share(odds: MatchupOdds, cat: str) -> float:
        return odds.category_win[cat] + odds.category_tie[cat] / 2

    return {
        "weekly_win_probability": {
            "before": round(side.before.win_share, 3),
            "after": round(side.after.win_share, 3),
            "change": round(side.win_delta, 3),
        },
        "expected_categories_won": {
            "before": round(side.before.expected_categories, 2),
            "after": round(side.after.expected_categories, 2),
        },
        "category_win_probability_change": {
            c: round(share(side.after, c) - share(side.before, c), 3) for c in categories
        },
        "must_drop": [p.name for p in side.dropped],
        "fills_open_spot_with": [p.name for p in side.added],
    }
