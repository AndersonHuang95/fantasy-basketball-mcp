"""How many of a player's upcoming starts they will actually play.

Absences come in streaks: someone who sat out last night is far more likely to
sit out the next game too. The odds of playing depend only on how many games in
a row were just missed, so every game played resets the streak.
"""

from collections.abc import Collection, Sequence
from functools import lru_cache

from .constants import PLAY_PROB_AFTER_MISSING
from .season import DAYS_PER_WEEK, ScoringPeriod

_LONGEST_STREAK = len(PLAY_PROB_AFTER_MISSING) - 1


@lru_cache(maxsize=256)
def play_probabilities(missed_games: int, games: int) -> tuple[float, ...]:
    """Chance of playing in each of the next ``games``, after ``missed_games`` in a row."""
    streaks = [0.0] * len(PLAY_PROB_AFTER_MISSING)
    streaks[min(missed_games, _LONGEST_STREAK)] = 1.0
    result = []
    for _ in range(games):
        plays = sum(s * p for s, p in zip(streaks, PLAY_PROB_AFTER_MISSING, strict=True))
        result.append(plays)
        sits = [s * (1 - p) for s, p in zip(streaks, PLAY_PROB_AFTER_MISSING, strict=True)]
        streaks = [plays, *sits[:-2], sits[-2] + sits[-1]]
    return tuple(result)


def games_played_moments(
    games: Sequence[ScoringPeriod],
    starts: Collection[ScoringPeriod],
    missed_games: int,
    separate_weeks: bool = False,
) -> tuple[float, float]:
    """Expected number of ``starts`` actually played, and its variance.

    ``games`` are all the games the player could appear in from now on, in order.
    It includes ones before the first start and ones spent on the fantasy bench,
    because streaks run through those too. ``separate_weeks`` adds up variance
    week by week, so a whole season can be scaled down to a typical week.
    """
    chance = play_probabilities(missed_games, len(games))
    after_playing = play_probabilities(0, len(games))
    started = [i for i, day in enumerate(games) if day in starts]
    variance = 0.0
    for a, i in enumerate(started):
        variance += chance[i] * (1 - chance[i])
        for j in started[a + 1 :]:
            if separate_weeks and games[j] // DAYS_PER_WEEK != games[i] // DAYS_PER_WEEK:
                break
            both = chance[i] * after_playing[j - i - 1]
            variance += 2 * (both - chance[i] * chance[j])
    return sum(chance[i] for i in started), variance
