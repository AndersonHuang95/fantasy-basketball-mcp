"""How many players a team may still add, this matchup and this season."""

import datetime as dt
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .season import MatchupPeriod


@dataclass(frozen=True)
class MoveRules:
    """The league's limits on adding players."""

    per_matchup: float | None
    per_day: bool  # per_matchup is really a daily allowance: 0.571 a day is 4 in a week with games every day
    per_season: int | None

    def matchup_limit(self, game_days: int) -> int | None:
        """Adds allowed in a matchup with this many days of NBA games, or None for no limit.

        ESPN skips days without games and rounds to the nearest whole number. In nine real weeks of a
        league allowing 0.571 a day, teams stopped at 4 adds with 7 game days, and at 3 with 6 or 5.
        """
        if self.per_matchup is None or self.per_matchup <= 0:
            return None
        return math.floor(self.per_matchup * (game_days if self.per_day else 1) + 0.5)


@dataclass(frozen=True)
class TeamMoves:
    by_matchup: Mapping[int, int]
    season: int
    waiver_rank: int | None


def parse_rules(settings: Mapping[str, Any]) -> MoveRules:
    raw = settings.get("acquisitionSettings") or {}
    season = raw.get("acquisitionLimit")
    return MoveRules(
        per_matchup=raw.get("matchupAcquisitionLimit"),
        per_day=bool(raw.get("matchupLimitPerScoringPeriod")),
        per_season=int(season) if season is not None and season > 0 else None,
    )


def parse_team_moves(teams: Iterable[Mapping[str, Any]]) -> dict[int, TeamMoves]:
    result = {}
    for team in teams:
        counter = team.get("transactionCounter") or {}
        result[int(team["id"])] = TeamMoves(
            by_matchup={int(k): int(v) for k, v in (counter.get("matchupAcquisitionTotals") or {}).items()},
            season=int(counter.get("acquisitions") or 0),
            waiver_rank=team.get("waiverRank"),
        )
    return result


def summarize_moves(
    rules: MoveRules, moves: TeamMoves, matchup_period: MatchupPeriod, days: int, days_off: Sequence[dt.date]
) -> dict[str, Any]:
    """Adds used and left in a matchup lasting ``days``. A limit of None means there is none."""
    used = moves.by_matchup.get(matchup_period, 0)
    limit = rules.matchup_limit(days - len(days_off))
    left = [
        cap - count for cap, count in ((limit, used), (rules.per_season, moves.season)) if cap is not None
    ]
    return {
        "used_this_matchup": used,
        "limit_this_matchup": limit,
        "left_this_matchup": max(min(left), 0) if left else None,
        "used_this_season": moves.season,
        "season_limit": rules.per_season,
        "waiver_rank": moves.waiver_rank,
        **({"limit_note": _limit_note(limit, days, days_off)} if rules.per_day and limit is not None else {}),
    }


def _limit_note(limit: int, days: int, days_off: Sequence[dt.date]) -> str:
    """Why this week's limit can differ from last week's."""
    adds = f"{limit} add{'' if limit == 1 else 's'} for this matchup"
    if not days_off:
        return f"{adds}. The limit depends on how many days have NBA games, so check each week."
    off = ", ".join(f"{day:%b} {day.day}" for day in days_off)
    return f"{adds}: only {days - len(days_off)} of {days} days have NBA games (none on {off}), which sets the limit."
