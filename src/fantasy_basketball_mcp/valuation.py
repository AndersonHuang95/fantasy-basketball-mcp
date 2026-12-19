"""Per-player stats and league-relative z-scores."""

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from .constants import (
    BLEND_PROJECTION_GAMES,
    BLEND_RECENT_MIN_GAMES,
    BLEND_RECENT_WEIGHT,
    CATEGORIES,
    COUNTING_CATS,
    EXPECTED_MINUTES,
    EXPECTED_MINUTES_BASE,
    LOWER_IS_BETTER,
    MAX_MINUTES,
    MIN_GAMES,
    RATIO_CATS,
    WINDOW_SUFFIX,
    StatWindow,
)
from .espn_types import EspnPlayer

_REQUIRED = (*COUNTING_CATS, "TO")
_SHOTS = ("FGM", "FGA", "FTM", "FTA")
RECENT_WINDOWS: tuple[StatWindow, ...] = ("last_30", "last_15", "last_7")  # longest first


def per_game(player: EspnPlayer, window: StatWindow) -> dict[str, float] | None:
    """Per-game stats for ``window``, or None when ESPN has no usable averages."""
    if window == "blend":
        return _blended(player)
    split = player.stats.get(f"{player.year}_{WINDOW_SUFFIX[window]}")
    avg = (split or {}).get("avg")
    if not avg or any(cat not in avg for cat in _REQUIRED):
        return None
    return {k: float(avg[k]) for k in (*_REQUIRED, *_SHOTS, "MIN") if k in avg}


def _blended(player: EspnPlayer) -> dict[str, float] | None:
    """Season average steadied by ESPN's projection, nudged toward recent form, at the expected minutes.

    This predicted the next week better than any single window on past seasons.
    """
    season, projected = per_game(player, "season"), per_game(player, "projected")
    if season is None or projected is None:
        return season or projected
    games = games_played(player)
    if games is None:
        return season
    weight = games / (games + BLEND_PROJECTION_GAMES)
    steady = _mix(season, projected, weight)
    recent = per_game(player, "last_30")
    recent_games = games_played(player, "last_30")
    enough = recent_games >= BLEND_RECENT_MIN_GAMES if recent_games is not None else games >= MIN_GAMES
    blend = _mix(recent, steady, BLEND_RECENT_WEIGHT) if recent and enough else steady
    if games < MIN_GAMES or not blend.get("MIN"):
        return blend
    scale = expected_minutes(player, steady["MIN"], blend["MIN"]) / blend["MIN"]
    return {stat: value * scale for stat, value in blend.items()}


def expected_minutes(player: EspnPlayer, steady: float, usual: float) -> float:
    """Minutes per game to expect next, from the season (``steady``) and the last 30, 15 and 7 days.

    A window with no minutes uses the next longer one, starting from ``usual``.
    """
    total = EXPECTED_MINUTES_BASE + EXPECTED_MINUTES["season"] * steady
    for window in RECENT_WINDOWS:
        usual = (per_game(player, window) or {}).get("MIN") or usual
        total += EXPECTED_MINUTES[window] * usual
    return min(total, MAX_MINUTES)


def _mix(a: Mapping[str, float], b: Mapping[str, float], weight: float) -> dict[str, float]:
    """``weight`` of ``a`` and the rest of ``b``, for the stats both have."""
    return {k: weight * a[k] + (1 - weight) * b[k] for k in a if k in b}


def games_played(player: EspnPlayer, window: StatWindow = "season") -> int | None:
    """Games played in ``window`` (ESPN omits GP from the averages)."""
    split = player.stats.get(f"{player.year}_{WINDOW_SUFFIX[window]}") or {}
    gp = (split.get("total") or {}).get("GP")
    return int(gp) if gp is not None else None


def projection_rates(player: EspnPlayer, window: StatWindow) -> tuple[dict[str, float] | None, StatWindow]:
    """Rates to project with, and the window they came from.

    Falls back to ESPN's projection when the requested window is missing or the
    player has barely played.
    """
    stats = per_game(player, window)
    if window == "blend":  # already leans on the projection when games are few
        return stats, window
    gp = games_played(player)
    if stats and (window == "projected" or gp is None or gp >= MIN_GAMES):
        return stats, window
    projected = per_game(player, "projected")
    return (projected, "projected") if projected else (stats, window)


@dataclass(frozen=True)
class Baseline:
    """Mean and spread of each category over the league's rostered players.

    Percentages are scored by volume-weighted impact, ``made - league_pct *
    attempted``, because 60% shooting on one attempt barely moves a team's FG%.
    Turnovers are negated so a positive z always helps.
    """

    categories: tuple[str, ...]
    league_pct: Mapping[str, float]
    mean: Mapping[str, float]
    stdev: Mapping[str, float]

    @classmethod
    def from_population(
        cls, population: Sequence[Mapping[str, float]], categories: Iterable[str] = CATEGORIES
    ) -> "Baseline":
        categories = tuple(categories)
        league_pct = {}
        for cat, (made, att) in RATIO_CATS.items():
            attempts = sum(p.get(att, 0.0) for p in population)
            league_pct[cat] = sum(p.get(made, 0.0) for p in population) / attempts if attempts else 0.0
        values = {
            cat: [v for p in population if (v := _raw(p, cat, league_pct)) is not None] for cat in categories
        }
        return cls(
            categories=categories,
            league_pct=league_pct,
            mean={c: statistics.fmean(v) if v else 0.0 for c, v in values.items()},
            stdev={c: statistics.pstdev(v) if len(v) > 1 else 0.0 for c, v in values.items()},
        )

    def z(self, stats: Mapping[str, float]) -> dict[str, float]:
        """z-score per category; missing data or zero spread is neutral."""
        return {cat: self._z_one(stats, cat) for cat in self.categories}

    def total(self, stats: Mapping[str, float]) -> float:
        return sum(self.z(stats).values())

    def _z_one(self, stats: Mapping[str, float], cat: str) -> float:
        raw = _raw(stats, cat, self.league_pct)
        if raw is None or self.stdev[cat] == 0:
            return 0.0
        z = (raw - self.mean[cat]) / self.stdev[cat]
        return -z if cat in LOWER_IS_BETTER else z


def _raw(stats: Mapping[str, float], cat: str, league_pct: Mapping[str, float]) -> float | None:
    if cat not in RATIO_CATS:
        return stats.get(cat)
    made, att = RATIO_CATS[cat]
    if made not in stats or att not in stats:
        return None
    return stats[made] - league_pct[cat] * stats[att]


def build_baseline(
    players: Iterable[EspnPlayer], window: StatWindow, categories: Iterable[str] = CATEGORIES
) -> Baseline:
    """Baseline from rostered players with enough games to be meaningful."""
    population = []
    for player in players:
        gp = games_played(player)
        if gp is not None and gp < MIN_GAMES:
            continue
        if stats := per_game(player, window):
            population.append(stats)
    return Baseline.from_population(population, categories)
