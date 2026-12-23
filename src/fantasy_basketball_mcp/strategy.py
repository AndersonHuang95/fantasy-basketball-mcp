"""What kind of week it is, and so what to do with it: push, protect a lead, swing, or punt.

Knows nothing about ESPN or MCP.
"""

from collections.abc import Sequence
from typing import Any, Literal

from .constants import (
    BLOWOUT_CHANCE,
    LIKELY_CATEGORY,
    PICKUP_GAIN_KEPT,
    TIGHT_CHANCE,
    WORTHWHILE_PICKUP_GAIN,
)
from .simulation import MatchupOdds

Situation = Literal["safe_win", "favored", "tight", "underdog", "long_shot"]
Recommendation = Literal["push", "protect_and_stash", "swing", "punt", "swing_or_punt"]


def classify(win_share: float) -> Situation:
    if win_share >= BLOWOUT_CHANCE:
        return "safe_win"
    if win_share <= 1 - BLOWOUT_CHANCE:
        return "long_shot"
    if win_share > TIGHT_CHANCE:
        return "favored"
    return "underdog" if win_share < 1 - TIGHT_CHANCE else "tight"


def recommend(
    win_share: float, best_case: float | None, may_punt: bool, each_category: bool
) -> Recommendation:
    """``best_case`` is the realistic win chance after every useful add, or None if it is not worked out.

    ``may_punt`` is False when a loss ends the season. ``each_category`` is True when every category won counts
    in the standings, so no week is ever settled.
    """
    situation = classify(win_share)
    if each_category or situation not in ("safe_win", "long_shot"):
        return "push"
    if situation == "safe_win":
        return "protect_and_stash"
    if not may_punt:
        return "swing"
    if best_case is None:
        return "swing_or_punt"
    gain = best_case - win_share
    enough = classify(best_case) != "long_shot" and gain >= WORTHWHILE_PICKUP_GAIN * PICKUP_GAIN_KEPT
    return "swing" if enough else "punt"


def category_groups(odds: MatchupOdds, categories: Sequence[str]) -> dict[str, Any]:
    """Which categories are settled, which are in play, and the easiest route to a majority."""
    chance = {c: odds.category_win[c] + odds.category_tie[c] / 2 for c in categories}
    ranked = sorted(categories, key=lambda c: chance[c], reverse=True)
    needed = len(categories) // 2 + 1
    return {
        "likely_won": [c for c in ranked if chance[c] >= LIKELY_CATEGORY],
        "in_play": [c for c in ranked if 1 - LIKELY_CATEGORY < chance[c] < LIKELY_CATEGORY],
        "likely_lost": [c for c in ranked if chance[c] <= 1 - LIKELY_CATEGORY],
        "needed_to_win": needed,
        "easiest_path_to_win": ranked[:needed],
    }


def _chance(share: float) -> str:
    """Simulations can all agree, but no unfinished week is certain."""
    if share > 0.99:
        return "over 99%"
    return "under 1%" if share < 0.01 else f"{share:.0%}"


def explain(recommendation: Recommendation, win_share: float) -> str:
    chance = _chance(win_share)
    return {
        "push": f"Still in play at {chance}. Aim pickups at the categories in play.",
        "protect_and_stash": (
            f"Very likely win at {chance}, though not certain. More pickups for this week add little, so use spare "
            "adds on players who help next week without hurting this one."
        ),
        "swing": (
            f"Long shot at {chance}. Playing it safe loses, so go all in on the easiest path to a majority and "
            "ignore the categories likely lost."
        ),
        "punt": (
            f"Long shot at {chance}, and even the best use of the adds left keeps it one. Treat it as a punt week: "
            "use the adds on players who help next week."
        ),
        "swing_or_punt": f"Long shot at {chance}. suggest_pickups works out whether to go all in or punt the week.",
    }[recommendation]


def describe(
    odds: MatchupOdds,
    categories: Sequence[str],
    *,
    may_punt: bool,
    each_category: bool,
    best_case: float | None = None,
) -> dict[str, Any]:
    recommendation = recommend(odds.win_share, best_case, may_punt, each_category)
    notes = []
    if classify(odds.win_share) == "long_shot" and not may_punt:
        notes.append("This is a playoff matchup, so there is no later week to save adds for.")
    if each_category:
        notes.append(
            "Every category counts in the standings in this league, so never write off a whole week."
        )
    return {
        "situation": classify(odds.win_share),
        "recommendation": recommendation,
        "why": " ".join((explain(recommendation, odds.win_share), *notes)),
        "categories": category_groups(odds, categories),
    }
