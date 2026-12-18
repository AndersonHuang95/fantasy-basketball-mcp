"""Choosing the best legal daily lineup."""

from collections.abc import Mapping, Sequence


def optimal_starters(
    candidates: Sequence[tuple[int, frozenset[str]]], slot_counts: Mapping[str, int]
) -> frozenset[int]:
    """Return the ids that start, given ``candidates`` ordered best first.

    Each candidate is ``(player_id, eligible_slots)``. Walk down the list and
    start a player whenever everyone already starting can be shuffled around to
    make room (an augmenting path in the player/slot graph). Sets of players who
    can be seated together form a transversal matroid, so this greedy choice is
    the true optimum, not an approximation.
    """
    slots = [name for name, count in slot_counts.items() for _ in range(count)]
    eligible = dict(candidates)
    seated: dict[int, int] = {}  # slot index -> player id

    def seat(player_id: int, visited: set[int]) -> bool:
        for index, name in enumerate(slots):
            if name not in eligible[player_id] or index in visited:
                continue
            visited.add(index)
            if index not in seated or seat(seated[index], visited):
                seated[index] = player_id
                return True
        return False

    for player_id, _ in candidates:
        if len(seated) == len(slots):
            break
        seat(player_id, set())
    return frozenset(seated.values())
