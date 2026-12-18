"""Shared category, window and modelling constants."""

from typing import Literal

COUNTING_CATS = ("PTS", "REB", "AST", "STL", "BLK", "3PM")
# category -> (made, attempted)
RATIO_CATS = {"FG%": ("FGM", "FGA"), "FT%": ("FTM", "FTA")}
CATEGORIES = (*COUNTING_CATS, *RATIO_CATS, "TO")
LOWER_IS_BETTER = frozenset({"TO"})

StatWindow = Literal["blend", "season", "last_7", "last_15", "last_30", "projected"]
# ESPN's own splits. "blend" is computed from these.
WINDOW_SUFFIX: dict[StatWindow, str] = {
    "season": "total",
    "last_7": "last_7",
    "last_15": "last_15",
    "last_30": "last_30",
    "projected": "projected",
}
Position = Literal["PG", "SG", "SF", "PF", "C", "G", "F", "UT"]

# Slots that never count toward a team's daily production.
BENCH_SLOT = "BE"
IR_SLOT = "IR"
NON_STARTING_SLOTS = frozenset({BENCH_SLOT, IR_SLOT, "", "Rookie"})

# Below this many games, season averages are noise, so projections fall back
# to ESPN's own projection.
MIN_GAMES = 5

DEFAULT_OUT_DAYS = 21  # OUT with nothing in ESPN's injury report (a guess)

# --- Measured settings ------------------------------------------------------
# From NBA game logs and one 16-team league's matchups, 2023-24 to 2025-26.
# README.md ("How accurate is it?") shows how the result scores on past weeks.

# Chance that a regular plays, by how many games in a row they just missed.
# The last entry covers every longer streak.
PLAY_PROB_AFTER_MISSING = (0.918, 0.546, 0.325, 0.226, 0.157, 0.159, 0.121, 0.143, 0.096, 0.092, 0.082, 0.053)

# Game-to-game spread of each box-score component, as variance / mean.
# 1.0 is what pure chance gives; above 1.0 is streakier.
DISPERSION: dict[str, float] = {
    "2PM": 1.08,
    "3PM": 1.09,
    "FGMISS": 0.98,
    "FTM": 1.89,
    "FTMISS": 1.23,
    "REB": 1.23,
    "AST": 1.12,
    "STL": 1.04,
    "BLK": 1.07,
    "TO": 0.97,
}
COMPONENTS = tuple(DISPERSION)
# Minutes swing by about this fraction per game and move all of a player's stats together.
MINUTES_SPREAD = 0.2

# How far a player's true average typically is from our estimate, as a fraction of it.
RATE_ERROR: dict[str, float] = {
    "2PM": 0.17,
    "3PM": 0.20,
    "FGMISS": 0.14,
    "FTM": 0.21,
    "FTMISS": 0.18,
    "REB": 0.16,
    "AST": 0.17,
    "STL": 0.20,
    "BLK": 0.21,
    "TO": 0.19,
}
SHARED_RATE_ERROR = 0.10  # the part that hits all of a player's stats at once (a bigger or smaller role)

# Pickups during the week add this much production per day left, give or take.
PICKUP_BOOST_PER_DAY = 0.011
PICKUP_SPREAD = 0.06

# The "blend" window: season average, with ESPN's projection counted as this
# many extra games, then mixed with the last 30 days.
BLEND_PROJECTION_GAMES = 10
BLEND_RECENT_WEIGHT = 0.3
BLEND_RECENT_MIN_GAMES = 3

SIMULATIONS = 4000
# The win-probability range replays the matchup under this many versions of how
# good the players really are, then reports the middle 80%.
RANGE_SCENARIOS = 100
RANGE_SIMULATIONS = 250  # per scenario
# Widest range that still earns each confidence level. On past matchups, the
# narrower the range, the more accurate the forecast.
HIGH_CONFIDENCE_WIDTH = 0.10
MEDIUM_CONFIDENCE_WIDTH = 0.20
# Differences smaller than this are treated as a wash in trade verdicts.
MEANINGFUL_WIN_PROB_DELTA = 0.01

REPLACEMENT_POOL_SIZE = 75  # most-owned free agents considered
REPLACEMENT_SAMPLE = 5  # replacement level = mean of this many best ones
