"""Move results in plain words: which categories get better or worse, and a 1-10 rating."""

from collections.abc import Mapping, Sequence
from typing import Any

from .simulation import MatchupOdds

CATEGORY_NAMES = {
    "PTS": "points",
    "REB": "rebounds",
    "AST": "assists",
    "STL": "steals",
    "BLK": "blocks",
    "3PM": "3-pointers",
    "FG%": "FG%",
    "FT%": "FT%",
    "TO": "turnovers",
}
SHOWN = 0.02  # smaller moves in a category's odds are noise
# Gain in win chance needed for each rating above 5; a loss of the same size mirrors it below 5.
RATING_STEPS = ((0.08, 10), (0.06, 9), (0.045, 8), (0.03, 7), (0.01, 6))
RATING_SCALE = (
    "rating: 5/10 is no real change. 6 is a gain of 1+ points in the chance of winning, 7 is 3+ (past "
    "'too close to call'), 8 is 4.5+, 9 is 6+, 10 is 8+; losses mirror this down to 1."
)


def rating(change: float) -> int:
    """5 for no change, higher for a gain in win chance, lower for a loss."""
    size = round(abs(change), 4)
    step = next((score for threshold, score in RATING_STEPS if size >= threshold), 5)
    return step if change >= 0 else max(1, 10 - step)


def in_words(
    before: MatchupOdds,
    after: MatchupOdds,
    categories: Sequence[str],
    *,
    gain: float | None = None,
    whose: str = "your",
    matchup: str = "a typical matchup",
) -> dict[str, Any]:
    """``gain`` overrides the simulated change in win chance, e.g. when it has been shrunk."""
    moved = {c: (_share(before, c), _share(after, c)) for c in categories}
    moved = {c: (b, a) for c, (b, a) in moved.items() if abs(a - b) >= SHOWN}
    better = [c for c, (b, a) in moved.items() if a > b]
    worse = [c for c, (b, a) in moved.items() if a < b]
    change = after.win_share - before.win_share if gain is None else gain
    start = before.win_share
    points = round(change * 100)
    return {
        "summary": _summary(better, worse, whose),
        "category_odds": {c: f"{_pct(b)} → {_pct(a)}" for c, (b, a) in moved.items()},
        "overall": (
            f"{whose.capitalize()} chance of winning {matchup}: {_pct(start)} → {_pct(start + change)} "
            f"({points:+d} point{'' if abs(points) == 1 else 's'})."
        ),
        "rating": f"{rating(change)}/10",
    }


def chance_in_words(
    chance: float, low: float, high: float, level: str, swings: Sequence[tuple[str, float, float]]
) -> str:
    """The win chance with everything that has to be said beside it.

    ``swings`` are the players who could move it a lot: name, chance if he plays, chance if he does not.
    """
    said = f"{_odds(chance)} to win (range {_odds(low)} to {_odds(high)}, {level} confidence)."
    for name, plays, out in swings:
        said += (
            f" It depends on whether {name} plays: {_odds(plays)} if he does, {_odds(out)} if he does not."
        )
    return said


def _odds(chance: float) -> str:
    """Never 0% or 100%: games remain."""
    return "over 99%" if chance > 0.99 else "under 1%" if chance < 0.01 else _pct(chance)


def _summary(better: Sequence[str], worse: Sequence[str], whose: str) -> str:
    parts = []
    if better:
        parts.append(f"Raises {whose} odds in {_join(better)}.")
    if worse:
        parts.append(f"Lowers {'them' if better else whose + ' odds'} in {_join(worse)}.")
    return " ".join(parts) or "Barely changes any category."


def _join(categories: Sequence[str]) -> str:
    names = [CATEGORY_NAMES.get(c, c) for c in categories]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _share(odds: MatchupOdds, category: str) -> float:
    return odds.category_win[category] + odds.category_tie[category] / 2


def _pct(share: float) -> str:
    return f"{round(share * 100)}%"


LIKELY = 0.6  # a category chance this far from a coin flip, either way, gets green or red
TABLE_KEY = "🟢 likely win (60%+), 🟡 toss-up, 🔴 likely loss (40% or less)"


def chance_mark(chance: float) -> str:
    """Green for a likely win, red for a likely loss, yellow in between."""
    if chance >= LIKELY:
        return "🟢"
    return "🔴" if chance <= 1 - LIKELY else "🟡"


def category_table(
    mine: Mapping[str, float],
    theirs: Mapping[str, float],
    chances: Mapping[str, float],
    categories: Sequence[str],
) -> list[dict[str, Any]]:
    """One row per category: both projected totals and your marked chance of winning it."""
    return [
        {
            "category": c,
            "you": mine[c],
            "opponent": theirs[c],
            "your_chance": f"{chance_mark(chances[c])} {round(100 * chances[c])}%",
        }
        for c in categories
    ]
