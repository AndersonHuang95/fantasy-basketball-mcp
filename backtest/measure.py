"""Step 2: measure the settings in constants.py from past game logs.

    uv run python backtest/measure.py

Prints each measured value next to the one the app uses now.
"""

import itertools
import math
from collections import defaultdict
from statistics import fmean

from fantasy_basketball_mcp.constants import (
    BLEND_PROJECTION_GAMES,
    COMPONENTS,
    DISPERSION,
    EXPECTED_MINUTES,
    EXPECTED_MINUTES_BASE,
    MIN_GAMES,
    MINUTES_SPREAD,
    PLAY_PROB_AFTER_MISSING,
    RATE_ERROR,
    SHARED_RATE_ERROR,
)
from fantasy_basketball_mcp.projection import to_components
from history import Player, average, known_rates, players, seasons_from_command_line

REGULAR_MINUTES = 20
REGULAR_GAMES = 25
NEXT_GAMES = 3  # about a week


def played(player: Player) -> list[tuple[int, dict[str, float]]]:
    return sorted((day, box) for day, box in player.games.items() if box["MIN"] > 0)


def jumps(values: list[float]) -> float:
    """Variance from game-to-game changes, so a slow change of role does not count as luck."""
    return fmean((b - a) ** 2 for a, b in itertools.pairwise(values)) / 2


def spread(regulars: list[list[dict[str, float]]]) -> tuple[dict[str, float], float]:
    variance, mean = defaultdict(float), defaultdict(float)
    for boxes in regulars:
        parts = [to_components(box) for box in boxes]
        for c in COMPONENTS:
            values = [p[c] for p in parts]
            variance[c] += jumps(values) * len(values)
            mean[c] += sum(values)
    minutes = [[b["MIN"] for b in boxes] for boxes in regulars]
    return (
        {c: variance[c] / mean[c] for c in COMPONENTS},
        fmean(math.sqrt(jumps(m)) / fmean(m) for m in minutes),
    )


def attendance(everyone: list[Player]) -> list[tuple[float, int]]:
    """Share who played, by games in a row just missed. Regulars only, judged on earlier games."""
    longest = len(PLAY_PROB_AFTER_MISSING) - 1
    counts = [[0, 0] for _ in PLAY_PROB_AFTER_MISSING]
    for player in everyone:
        minutes: list[float] = []
        streak = 0
        for day in sorted(player.games):
            now = player.games[day]["MIN"]
            if len(minutes) >= 8 and fmean(minutes[-15:]) >= REGULAR_MINUTES:
                counts[min(streak, longest)][0] += now > 0
                counts[min(streak, longest)][1] += 1
            if now > 0:
                minutes.append(now)
            streak = 0 if now > 0 else streak + 1
    return [(hit / max(total, 1), total) for hit, total in counts]


def rate_error(everyone: list[Player], luck: dict[str, float]) -> tuple[dict[str, float], float]:
    """How far the blended average is from the next few games, beyond what luck explains."""
    pairs = []
    for player in everyone:
        games = played(player)
        if len(games) < REGULAR_GAMES or fmean(b["MIN"] for _, b in games) < REGULAR_MINUTES:
            continue
        for n in range(8, len(games) - NEXT_GAMES, 5):
            guess = to_components(known_rates(player, games[n][0]))
            actual = to_components(average([box for _, box in games[n : n + NEXT_GAMES]]))
            pairs.append((guess, actual))

    def size(a: str, b: str) -> float:
        return fmean(actual[a] * actual[b] for _, actual in pairs)

    own = {}
    for c in COMPONENTS:
        error = fmean((guess[c] - actual[c]) ** 2 for guess, actual in pairs)
        by_luck = luck[c] * fmean(actual[c] for _, actual in pairs) / NEXT_GAMES
        own[c] = math.sqrt(max(error - by_luck, 0) / size(c, c))
    together = [
        fmean((g[a] - f[a]) * (g[b] - f[b]) for g, f in pairs) / size(a, b)
        for a, b in itertools.combinations(COMPONENTS, 2)
    ]
    return own, math.sqrt(max(fmean(together) - MINUTES_SPREAD**2 / NEXT_GAMES, 0))


def minutes_weights(everyone: list[Player]) -> list[float]:
    """Best mix of season, 30, 15 and 7 day minutes (and a constant) to predict the next few games."""
    rows = []
    for player in everyone:
        games = [(day, box["MIN"]) for day, box in played(player)]
        for n in range(MIN_GAMES, len(games) - NEXT_GAMES, 3):
            today = games[n][0]
            season = fmean(m for _, m in games[:n])
            projected = (player.projected or {}).get("MIN") or season
            steady = (n * season + BLEND_PROJECTION_GAMES * projected) / (n + BLEND_PROJECTION_GAMES)
            row, usual = [steady], steady
            for days in (30, 15, 7):
                recent = [m for day, m in games[:n] if day >= today - days]
                usual = fmean(recent) if recent else usual
                row.append(usual)
            rows.append(([*row, 1.0], fmean(m for _, m in games[n : n + NEXT_GAMES])))
    return least_squares(rows)


def least_squares(rows: list[tuple[list[float], float]]) -> list[float]:
    """Weights that minimise the squared miss, by Gaussian elimination."""
    size = len(rows[0][0])
    table = [
        [sum(x[i] * x[j] for x, _ in rows) for j in range(size)] + [sum(x[i] * y for x, y in rows)]
        for i in range(size)
    ]
    for i in range(size):
        pivot = [v / table[i][i] for v in table[i]]
        table = [
            pivot if k == i else [v - row[i] * p for v, p in zip(row, pivot, strict=True)]
            for k, row in enumerate(table)
        ]
    return [row[-1] for row in table]


def main() -> None:
    seasons = seasons_from_command_line("players", __doc__)
    everyone = [p for season in seasons for p in players(season).values()]
    logs = [[box for _, box in played(p)] for p in everyone]
    regulars = [g for g in logs if len(g) >= REGULAR_GAMES and fmean(b["MIN"] for b in g) >= REGULAR_MINUTES]
    luck, minutes = spread(regulars)
    own, shared = rate_error(everyone, luck)

    print(f"Seasons {seasons}: {len(regulars)} regulars, {sum(map(len, regulars)):,} games\n")
    print(
        f"{'':8}{'DISPERSION':>20}{'RATE_ERROR':>20}\n{'':8}{'measured':>12}{'app':>8}{'measured':>12}{'app':>8}"
    )
    for c in COMPONENTS:
        print(f"{c:8}{luck[c]:12.2f}{DISPERSION[c]:8.2f}{own[c]:12.2f}{RATE_ERROR[c]:8.2f}")
    print(f"\nMINUTES_SPREAD     measured {minutes:.2f}, app {MINUTES_SPREAD:.2f}")
    print(f"SHARED_RATE_ERROR  measured {shared:.2f}, app {SHARED_RATE_ERROR:.2f}")
    app_weights = [*EXPECTED_MINUTES.values(), EXPECTED_MINUTES_BASE]
    print("\nEXPECTED_MINUTES   measured   app")
    for name, value, app in zip(
        [*EXPECTED_MINUTES, "base"], minutes_weights(everyone), app_weights, strict=True
    ):
        print(f"{name:17}{value:10.2f}{app:6.2f}")
    print("\nPLAY_PROB_AFTER_MISSING\n missed  measured    app   games")
    for missed, ((share, n), app) in enumerate(
        zip(attendance(everyone), PLAY_PROB_AFTER_MISSING, strict=True)
    ):
        print(f"{missed:7}{share:10.3f}{app:7.3f}{n:8,}")


if __name__ == "__main__":
    main()
