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

# Roster moves add this much production per day left, give or take. The spread covers everything else we cannot see
# coming too, mostly injuries, so it was set by how often past favorites won (backtest/replay.py).
PICKUP_BOOST_PER_DAY = 0.011
PICKUP_SPREAD_PER_DAY = 0.02

# The "blend" window: season average, with ESPN's projection counted as this
# many extra games, then mixed with the last 30 days.
BLEND_PROJECTION_GAMES = 10
BLEND_RECENT_WEIGHT = 0.3
BLEND_RECENT_MIN_GAMES = 3
# The blend's per-minute production is then scaled to the minutes a player should get next:
# these shares of each window's average, plus a constant. Reacts to a new role in days, not weeks.
EXPECTED_MINUTES: dict[StatWindow, float] = {"season": 0.19, "last_30": 0.32, "last_15": 0.13, "last_7": 0.28}
EXPECTED_MINUTES_BASE = 2.6
MAX_MINUTES = 42.0

SIMULATIONS = 4000
# The win-probability range replays the matchup under this many versions of how
# good the players really are, then reports the middle 80%.
RANGE_SCENARIOS = 100
RANGE_SIMULATIONS = 250  # per scenario
# Widest range that still earns each confidence level. On past matchups, the
# narrower the range, the more accurate the forecast.
HIGH_CONFIDENCE_WIDTH = 0.10
MEDIUM_CONFIDENCE_WIDTH = 0.20

# Trades. On past seasons the predicted direction was right 82% of the time for changes
# of 6 points or more, but only 57% below 3 (backtest/trades.py).
MEANINGFUL_WIN_PROB_DELTA = 0.03
COIN_FLIP_GAP = 0.01  # options closer than this are the same, whatever their stats say. A judgment call.
# A category is strong or weak by its chance to be won against the rest of the league.
STRONG_CATEGORY = 0.60
WEAK_CATEGORY = 0.25  # past teams this weak kept losing it, so it is a candidate to punt

# Pickups. Past pickups delivered this share of the simulated gain, and gains below
# the second number barely changed results (backtest/pickups.py).
PICKUP_GAIN_KEPT = 0.4
WORTHWHILE_PICKUP_GAIN = 0.06  # before shrinking
PICKUP_SIMULATIONS = 2000
# A dated schedule of pickups compares many more options, so more of a small gain is luck. On past weeks, those below
# this helped too little to tell from luck (backtest/streaming.py). They still count when the moves would clear the
# bar above if all made at once, so that the tools agree. Schedules for one spot need only the bar above.
WORTHWHILE_SCHEDULE_GAIN = 0.12  # before shrinking

# Strategy. A judgment call, not a measurement: past favorites given 80-90% won 81% of the time, and 90%+ won 93%.
BLOWOUT_CHANCE = 0.85  # a win or a loss this likely is a lopsided matchup
TIGHT_CHANCE = 0.65  # neither side above this
LIKELY_CATEGORY = 0.75  # a category this likely to be won, or lost, is not one to chase
MAX_STASH_COST = 0.02  # win chance a likely winner may give up this week to help next week

REPLACEMENT_POOL_SIZE = 75  # most-owned free agents considered
REPLACEMENT_SAMPLE = 5  # replacement level = mean of this many best ones
