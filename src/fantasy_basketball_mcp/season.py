"""Mapping between ESPN scoring periods (days), dates and matchup weeks."""

import datetime as dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import NewType
from zoneinfo import ZoneInfo

NBA_TIMEZONE = ZoneInfo("America/New_York")
DAYS_PER_WEEK = 7

# ESPN calls both of these a "period". Separate types stop them being mixed up.
ScoringPeriod = NewType("ScoringPeriod", int)  # one DAY, counted from opening night
MatchupPeriod = NewType("MatchupPeriod", int)  # one head-to-head matchup, usually a week

BEFORE_SEASON = ScoringPeriod(0)  # as a start or end date, means "does not apply"


def now_eastern() -> dt.datetime:
    return dt.datetime.now(tz=NBA_TIMEZONE)


def days_after(period: ScoringPeriod, days: int) -> ScoringPeriod:
    return ScoringPeriod(period + days)


def day_range(first: ScoringPeriod, last: ScoringPeriod) -> tuple[ScoringPeriod, ...]:
    """Every day from ``first`` to ``last``, inclusive."""
    return tuple(ScoringPeriod(p) for p in range(first, last + 1))


@dataclass(frozen=True)
class SeasonCalendar:
    """ESPN numbers days from opening night and groups them into Mon-Sun weeks.

    Week 1 is the partial week from opening night to the first Sunday. A
    matchup usually spans one week; ``matchup_weeks`` covers the exceptions.
    """

    opening_day: dt.date
    matchup_weeks: Mapping[MatchupPeriod, tuple[int, ...]]
    final_period: ScoringPeriod

    @classmethod
    def from_schedule(
        cls,
        game_times_ms: Mapping[ScoringPeriod, Iterable[int]],
        matchup_weeks: Mapping[MatchupPeriod, tuple[int, ...]],
        final_period: ScoringPeriod,
    ) -> "SeasonCalendar":
        """Infer opening day from the first scoring period that has games."""
        for period in sorted(game_times_ms):
            times = list(game_times_ms[period])
            if times:
                day = dt.datetime.fromtimestamp(min(times) / 1000, tz=NBA_TIMEZONE).date()
                return cls(day - dt.timedelta(days=period - 1), matchup_weeks, final_period)
        raise ValueError("ESPN has not published the NBA schedule for this season yet.")

    def date_of(self, period: ScoringPeriod) -> dt.date:
        return self.opening_day + dt.timedelta(days=period - 1)

    def period_of(self, day: dt.date) -> ScoringPeriod:
        return ScoringPeriod((day - self.opening_day).days + 1)

    def days_in_week(self, week: int) -> tuple[ScoringPeriod, ...]:
        first_week_days = 7 - self.opening_day.weekday()
        if week <= 1:
            return day_range(ScoringPeriod(1), ScoringPeriod(first_week_days))
        start = ScoringPeriod(first_week_days + 1 + (week - 2) * 7)
        return day_range(start, days_after(start, 6))

    def days_in_matchup(self, matchup_period: MatchupPeriod) -> tuple[ScoringPeriod, ...]:
        weeks = self.matchup_weeks.get(matchup_period)
        if not weeks:
            raise ValueError(f"Matchup period {matchup_period} is not on this league's schedule.")
        days = tuple(p for week in weeks for p in self.days_in_week(week) if p <= self.final_period)
        if not days:
            raise ValueError(f"Matchup period {matchup_period} falls after the season ends.")
        return days
