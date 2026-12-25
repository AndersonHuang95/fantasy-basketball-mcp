"""What to expect from a player: when they are back, how likely they are to
play, and which games they have left.

This is where the injury rules live; see ``OutlookBuilder._availability``.
"""

import datetime as dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from espn_api.basketball.constant import PRO_TEAM_MAP

from .constants import (
    CATEGORIES,
    COMPONENTS,
    DEFAULT_OUT_DAYS,
    IR_SLOT,
    NON_STARTING_SLOTS,
    StatWindow,
)
from .espn import LeagueData
from .espn_types import EspnPlayer
from .projection import PlayerOutlook, to_components
from .season import BEFORE_SEASON, ScoringPeriod, days_after
from .valuation import Baseline, projection_rates

HEALTHY_STATUSES = frozenset({None, "", "ACTIVE", "NORMAL", "PROBABLE"})
OUT_STATUS = "OUT"
QUESTIONABLE_STATUSES = frozenset({"DAY_TO_DAY", "QUESTIONABLE", "DOUBTFUL"})


@dataclass(frozen=True)
class OutlookNote:
    """An assumption behind one player's projection, surfaced to the LLM."""

    name: str
    note: str
    is_guess: bool = False  # ESPN gave us nothing to go on


@dataclass(frozen=True)
class OutlookBuilder:
    """Turns espn-api players into ``PlayerOutlook`` at a fixed moment."""

    data: LeagueData
    baseline: Baseline
    window: StatWindow
    now: dt.datetime
    return_dates: Mapping[str, dt.date]  # casefolded name -> date

    @property
    def today(self) -> ScoringPeriod:
        """Current scoring period."""
        return self.data.league.scoringPeriodId

    def build(self, player: EspnPlayer) -> tuple[PlayerOutlook, OutlookNote | None]:
        """The outlook, plus any assumption behind it."""
        rates, source = projection_rates(player, self.window)
        components = to_components(rates) if rates else None
        if rates is None or components is None:
            return self._without_stats(player), OutlookNote(
                player.name, "No stats available; counted as zero.", is_guess=True
            )
        available_from, missed_games, note, is_guess = self._availability(player)
        if source != self.window:
            fallback = f"Too little {self.window} data; used ESPN's projected averages."
            note = f"{note} {fallback}" if note else fallback
        ratings = self.baseline.z(rates)
        outlook = PlayerOutlook(
            player_id=player.playerId,
            name=player.name,
            slots=frozenset(s for s in player.eligibleSlots if s not in NON_STARTING_SLOTS),
            components=components,
            value=sum(ratings.values()),
            category_values=ratings,
            game_periods=self._upcoming_games(player),
            available_from=available_from,
            missed_games=missed_games,
            on_ir=player.lineupSlot == IR_SLOT,
            ruled_out=player.injuryStatus == OUT_STATUS and available_from > self.today,
        )
        return outlook, OutlookNote(player.name, note, is_guess) if note else None

    def build_all(
        self, players: Iterable[EspnPlayer]
    ) -> tuple[tuple[PlayerOutlook, ...], tuple[OutlookNote, ...]]:
        built = [self.build(p) for p in players]
        return tuple(o for o, _ in built), tuple(n for _, n in built if n)

    def _without_stats(self, player: EspnPlayer) -> PlayerOutlook:
        """Produces nothing but still occupies a roster spot."""
        nothing = dict.fromkeys((*CATEGORIES, "FGM", "FGA", "FTM", "FTA"), 0.0)
        return PlayerOutlook(
            player_id=player.playerId,
            name=player.name,
            slots=frozenset(),
            components=dict.fromkeys(COMPONENTS, 0.0),
            value=self.baseline.total(nothing),
            game_periods=self._upcoming_games(player),
            on_ir=player.lineupSlot == IR_SLOT,
        )

    def _availability(self, player: EspnPlayer) -> tuple[ScoringPeriod, int, str | None, bool]:
        """``(available_from, missed_games, note, is_guess)`` for a player.

        First match wins:
        1. The caller's override: available from that date at normal odds.
        2. A healthy fantasy status: available now. The injury report is ignored.
        3. An injury report dated after today: out until then, and still treated
           as having just missed a game, because reported dates are optimistic.
           A player listed out never plays today, whatever the date says.
        4. Questionable: may play today, at the odds of someone who just missed a game.
        5. Anything else is out for DEFAULT_OUT_DAYS, flagged as a guess.
        """
        calendar = self.data.calendar
        override = self.return_dates.get(player.name.casefold())
        if override:
            return (
                calendar.period_of(override),
                0,
                f"Assumed available from {override} (your input).",
                False,
            )
        status = player.injuryStatus or None
        if status in HEALTHY_STATUSES:
            return BEFORE_SEASON, 0, None, False
        questionable = status in QUESTIONABLE_STATUSES
        report = (self.data.injuries or {}).get(player.playerId)
        if report and not (questionable and calendar.period_of(report.return_date) <= self.today):
            # Listed out with a return date of today still means "not today".
            period = max(calendar.period_of(report.return_date), days_after(self.today, 1))
            note = f"{status}: ESPN's earliest return is {calendar.date_of(period)}. {report.comment}"
            return period, 1, note.strip(), False
        if questionable:
            note = f"{status}: may miss games in the next few days. {report.comment if report else ''}"
            return BEFORE_SEASON, 1, note.strip(), False
        period = days_after(self.today, DEFAULT_OUT_DAYS)
        why = (
            "ESPN's injury report was unavailable"
            if self.data.injuries is None
            else "no return date from ESPN"
        )
        return (
            period,
            1,
            f"{status}: {why}, so this is a guess: out until {calendar.date_of(period)}.",
            True,
        )

    def tip_off_today(self, player: EspnPlayer) -> dt.datetime | None:
        """When his NBA team plays today, or None."""
        games = self.data.league.pro_schedule.get(_pro_team_id(player), {}).get(str(self.today), ())
        start = min((g["date"] for g in games), default=None)
        return None if start is None else dt.datetime.fromtimestamp(start / 1000, tz=dt.UTC)

    def _upcoming_games(self, player: EspnPlayer) -> frozenset[ScoringPeriod]:
        """Periods with a game that has not tipped off; earlier ones are already scored.

        For a player on waivers, only games after they clear count.
        """
        by_period = self.data.league.pro_schedule.get(_pro_team_id(player), {})
        waiver = (self.data.waivers or {}).get(player.playerId)
        if waiver and waiver.clears_at is None:
            return frozenset()  # no date, so do not promise any games
        start = max(self.now, waiver.clears_at) if waiver and waiver.clears_at else self.now
        start_ms = start.timestamp() * 1000
        return frozenset(
            ScoringPeriod(int(period))
            for period, games in by_period.items()
            if any(g["date"] > start_ms for g in games)
        )


def _pro_team_id(player: EspnPlayer) -> int:
    """ESPN's id for the player's NBA team; 0 (no games) for a free agent."""
    return next((tid for tid, abbrev in PRO_TEAM_MAP.items() if abbrev == player.proTeam), 0)


def parse_return_dates(raw: Mapping[str, str] | None, known_names: Iterable[str]) -> dict[str, dt.date]:
    """Validate ``{player name: ISO date}`` input from the LLM."""
    names = {n.casefold() for n in known_names}
    parsed = {}
    for name, value in (raw or {}).items():
        key = name.strip().casefold()
        if key not in names:
            raise ValueError(f"return_dates: no player named {name!r} in this analysis. Use the full name.")
        try:
            parsed[key] = dt.date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"return_dates: {value!r} for {name} is not a YYYY-MM-DD date.") from exc
    return parsed
