"""Is a player's role changing, and why?

This explains the numbers; it does not change them. Expected minutes already
react to recent games (``valuation.expected_minutes``). How long an absence will
keep helping a teammate could not be tested, because past injury reports are gone.
"""

from collections.abc import Iterable
from typing import Any

from .espn import LeagueData
from .espn_types import EspnPlayer
from .outlook import HEALTHY_STATUSES
from .season import ScoringPeriod
from .valuation import games_played, per_game

ROLE_CHANGE = 0.20  # recent minutes this far from the season average
REGULAR_MINUTES = 24  # a teammate whose absence frees real playing time
# Games in the new role -> share of the jump in minutes that lasted over the next three (2023-24 to 2026-27).
JUMP_THAT_LASTS = {1: 0.37, 2: 0.52, 3: 0.60, 5: 0.72, 8: 0.82}


def describe_role(
    player: EspnPlayer, others: Iterable[EspnPlayer], data: LeagueData, last_day: ScoringPeriod
) -> dict[str, Any]:
    """Recent minutes against the season, and regulars missing from the same NBA team.

    ``others`` is everyone we know of, rostered or not. ``last_day`` is the end of the matchup.
    """
    season = (per_game(player, "season") or {}).get("MIN")
    recent = (per_game(player, "last_7") or {}).get("MIN")
    games = games_played(player, "last_7") or 0
    missing = [_absence(p, data, last_day) for p in others if _is_missing_regular(p, player)]
    report: dict[str, Any] = {"regular_teammates_out": missing}
    if not season or not recent:
        return {"trend": "unknown", **report}
    change = recent / season - 1
    trend = "growing" if change >= ROLE_CHANGE else "shrinking" if change <= -ROLE_CHANGE else "steady"
    report = {
        "trend": trend,
        "minutes_season": round(season, 1),
        "minutes_last_7_days": round(recent, 1),
        "games_last_7_days": games,
        **report,
    }
    if trend == "growing":
        lasts = next((v for n, v in sorted(JUMP_THAT_LASTS.items(), reverse=True) if games >= n), 0.0)
        report["caution"] = (
            f"Based on {games} game(s). After a jump this recent, about {lasts:.0%} of the extra minutes last."
        )
    return report


def _is_missing_regular(other: EspnPlayer, player: EspnPlayer) -> bool:
    return (
        other.playerId != player.playerId
        and other.proTeam == player.proTeam
        and other.proTeam != "FA"
        and other.injuryStatus not in HEALTHY_STATUSES
        and (per_game(other, "season") or {}).get("MIN", 0.0) >= REGULAR_MINUTES
    )


def _absence(player: EspnPlayer, data: LeagueData, last_day: ScoringPeriod) -> dict[str, Any]:
    report = (data.injuries or {}).get(player.playerId)
    return {
        "name": player.name,
        "status": player.injuryStatus,
        "earliest_return": str(report.return_date) if report else None,
        "could_return_this_matchup": data.calendar.period_of(report.return_date) <= last_day
        if report
        else None,
    }
