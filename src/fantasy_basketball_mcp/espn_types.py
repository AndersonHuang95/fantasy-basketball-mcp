"""Shapes of the espn-api objects this server reads.

espn-api is untyped, so these describe only the attributes we use, as observed
in real responses. They help readers, editors and the type checker, but nothing
enforces them at runtime: if ESPN changes its data, these will not notice.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from .season import MatchupPeriod, ScoringPeriod

# NBA team id -> scoring period (as a string) -> games that day, e.g.
# {2: {"60": [{"date": 1797638400000, ...}]}}, with tip-off in epoch milliseconds.
ProSchedule = Mapping[int, Mapping[str, Sequence[Mapping[str, Any]]]]

# Category -> score, e.g. {"PTS": {"score": 360.0, "result": "WIN"}}. Also holds
# unscored FGM/FGA/FTM/FTA. None before the matchup starts.
CategoryScores = Mapping[str, Mapping[str, Any]]


class EspnPlayer(Protocol):
    playerId: int
    name: str
    year: int  # season label, used in the keys of ``stats``
    position: str
    eligibleSlots: Sequence[str]  # includes combined slots such as "SG/SF"
    lineupSlot: str  # "PG", "BE" (bench), "IR", or "" for a free agent
    proTeam: str  # "NYK"; "FA" if not on an NBA team
    injuryStatus: str | None  # "ACTIVE", "DAY_TO_DAY", "OUT"
    # {"2027_total": {"avg": {"PTS": 21.2, ...}, "total": {"GP": 25, ...}}}
    # Other keys end in _last_7, _last_15, _last_30 or _projected. "avg" can be None.
    stats: Mapping[str, Mapping[str, Any]]
    news: Sequence[Mapping[str, Any]]


class EspnTeam(Protocol):
    team_id: int
    team_name: str
    team_abbrev: str
    roster: Sequence[EspnPlayer]
    owners: Sequence[Mapping[str, Any]]  # each has an "id" equal to that user's SWID
    wins: int
    losses: int
    ties: int


class EspnMatchup(Protocol):
    # A side with no team (a bye) is the int 0.
    home_team: EspnTeam | int
    away_team: EspnTeam | int
    home_team_cats: CategoryScores | None
    away_team_cats: CategoryScores | None
    winner: str  # "UNDECIDED" until the matchup ends


class EspnActivity(Protocol):
    date: int  # epoch milliseconds
    actions: Sequence[tuple[Any, str, str, str]]  # (team, action, player name, position)


class EspnSettings(Protocol):
    name: str
    scoring_type: str | None  # "H2H_MOST_CATEGORIES", "H2H_POINTS", ...
    team_count: int
    reg_season_count: int
    playoff_team_count: int
    trade_deadline: int  # epoch milliseconds; 0 if none
    faab: bool
    acquisition_limit: int | None
    matchup_acquisition_limit: float | None


class EspnLeague(Protocol):
    espn_request: Any  # for endpoints espn-api has no method for
    teams: Sequence[EspnTeam]
    settings: EspnSettings
    pro_schedule: ProSchedule
    player_map: Mapping[Any, Any]  # both directions: name -> id and id -> name
    scoringPeriodId: ScoringPeriod  # today
    finalScoringPeriod: ScoringPeriod
    currentMatchupPeriod: MatchupPeriod

    def get_team_data(self, team_id: int) -> EspnTeam | None: ...
    def standings(self) -> Sequence[EspnTeam]: ...
    def scoreboard(self, matchupPeriod: MatchupPeriod | None = None) -> Sequence[EspnMatchup]: ...
    def free_agents(self, *, size: int = 50, position: str | None = None) -> Sequence[EspnPlayer]: ...
    def recent_activity(self, size: int = 25) -> Sequence[EspnActivity]: ...
    def player_info(
        self, *, playerId: int, include_news: bool = False
    ) -> EspnPlayer | list[EspnPlayer] | None: ...
