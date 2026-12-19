"""The score of a matchup, including games played today.

ESPN keeps two scores. The settled one gains a day's games overnight; the live
one moves during games. espn-api's ``scoreboard`` only reads the settled one,
which is missing today's games until the next morning, so we ask ESPN directly.
"""

import datetime as dt
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from espn_api.basketball.constant import STATS_MAP

from .espn_types import CategoryScores, EspnLeague, EspnTeam
from .season import MatchupPeriod, now_eastern

SETTLED = "cumulativeScore"
LIVE = "cumulativeScoreLive"
NOT_LIVE = "ESPN sent no live score, so today's games may be missing from it."


@dataclass(frozen=True)
class MatchupScore:
    """One matchup from one team's side. Scores are empty before it starts."""

    opponent: EspnTeam | None  # None for a bye
    mine: CategoryScores
    theirs: CategoryScores
    winner: str  # "UNDECIDED" until the matchup ends
    fetched_at: dt.datetime
    note: str | None = None  # why the score may be incomplete


def fetch_score(league: EspnLeague, team_id: int, matchup_period: MatchupPeriod) -> MatchupScore:
    """The live score, or the settled one if ESPN does not send a live one for both teams."""
    fetched_at = now_eastern()
    wanted = {"schedule": {"filterMatchupPeriodIds": {"value": [matchup_period]}}}
    payload = league.espn_request.league_get(
        params={"view": ["mMatchupScore", "mScoreboard"], "scoringPeriodId": league.scoringPeriodId},
        headers={"x-fantasy-filter": json.dumps(wanted)},
    )
    for game in payload["schedule"]:
        sides = [game[side] for side in ("home", "away") if side in game]
        mine = next((s for s in sides if s["teamId"] == team_id), None)
        if mine is None or game["matchupPeriodId"] != matchup_period:
            continue
        theirs = next((s for s in sides if s is not mine), None)
        is_live = all(_by_category(s, LIVE) for s in sides)
        field = LIVE if is_live else SETTLED
        may_be_behind = theirs is not None and matchup_period == league.currentMatchupPeriod and not is_live
        return MatchupScore(
            opponent=league.get_team_data(theirs["teamId"]) if theirs else None,
            mine=_by_category(mine, field),
            theirs=_by_category(theirs, field) if theirs else {},
            winner=game.get("winner", "UNDECIDED"),
            fetched_at=fetched_at,
            note=NOT_LIVE if may_be_behind else None,
        )
    raise ValueError("No matchup found for that team and period (bye week or schedule not published).")


def _by_category(side: Mapping[str, Any], field: str) -> CategoryScores:
    scores = (side.get(field) or {}).get("scoreByStat") or {}
    return {STATS_MAP.get(stat_id, stat_id): score for stat_id, score in scores.items()}
