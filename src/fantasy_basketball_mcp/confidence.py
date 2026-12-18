"""How much to trust a win probability, in words.

Confidence is about the number, not the team: "52%, high confidence" means we
are sure the matchup is close.
"""

from collections.abc import Sequence
from typing import Any, Literal

from .constants import HIGH_CONFIDENCE_WIDTH, MEDIUM_CONFIDENCE_WIDTH

Level = Literal["low", "medium", "high"]
_LEVELS: tuple[Level, ...] = ("low", "medium", "high")


def describe_confidence(low: float, high: float, guesses: Sequence[str]) -> dict[str, Any]:
    """Level and reason, from the width of the range and how much was guessed.

    A range that barely moves however good the players turn out to be earns
    "high". Any guess, such as an unknown return date, costs one level.
    """
    width = high - low
    rank = 2 if width <= HIGH_CONFIDENCE_WIDTH else 1 if width <= MEDIUM_CONFIDENCE_WIDTH else 0
    reason = (
        f"The win probability could be {low:.0%} to {high:.0%} depending on how good the players really are."
    )
    if guesses:
        rank = max(rank - 1, 0)
        reason += f" Lowered because of guesses: {'; '.join(guesses)}."
    return {"level": _LEVELS[rank], "why": reason}
