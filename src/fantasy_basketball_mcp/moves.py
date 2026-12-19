"""How many players a team may still add, this matchup and this season."""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .season import MatchupPeriod

ROUNDING_ALLOWANCE = 0.05  # a daily limit times 7 or 14 days can land just under a whole number


@dataclass(frozen=True)
class MoveRules:
    """The league's limits on adding players."""

    per_matchup: float | None
    per_day: bool  # per_matchup is really a daily allowance: 0.571 a day is 4 in a 7-day matchup
    per_season: int | None

    def matchup_limit(self, days: int) -> int | None:
        """Adds allowed in a matchup this long, or None for no limit."""
        if self.per_matchup is None or self.per_matchup <= 0:
            return None
        allowed = self.per_matchup * (days if self.per_day else 1)
        # Part of an add is no add, but 0.571 * 7 = 3.997 means 4.
        return math.floor(allowed + ROUNDING_ALLOWANCE)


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
    rules: MoveRules, moves: TeamMoves, matchup_period: MatchupPeriod, days: int
) -> dict[str, int | None]:
    """Adds used and left. A limit of None means there is none."""
    used = moves.by_matchup.get(matchup_period, 0)
    limit = rules.matchup_limit(days)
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
    }
