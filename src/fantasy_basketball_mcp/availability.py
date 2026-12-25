"""How much the matchup depends on who plays.

The forecast averages over whether a doubtful player suits up, which can hide two very different weeks.
This splits them apart: the win chance if he plays, and if he misses the rest of the matchup.
"""

import datetime as dt
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import product
from typing import Any, Literal

from .attendance import games_played_moments
from .constants import COIN_FLIP_GAP, HIGH_CONFIDENCE_WIDTH
from .espn_types import EspnPlayer
from .outlook import HEALTHY_STATUSES, OutlookBuilder
from .projection import PlayerOutlook
from .season import ScoringPeriod, days_after

MAX_PLAYERS_SHOWN = 3

Side = Literal["mine", "opponent"]
ReturnDates = Mapping[str, dt.date]  # casefolded name -> date
# Win chance with these return dates changed, and these players (by id) taken off injured reserve.
WinChance = Callable[[ReturnDates, Collection[int]], float]
BASIS = (
    "win_probability averages over whether these players suit up, assuming each plays share_of_games_assumed of his "
    "scheduled games. if_plays means available from his earliest return at a healthy player's odds; if_out means he "
    "misses the rest of this matchup; gap is the difference (0.02 is 2 points). win_probability_range does not cover "
    "this. If news settles it, pass that player's return_dates_if_plays or return_dates_if_out as return_dates, here "
    "or in suggest_pickups. on_injured_reserve: win_probability leaves him out entirely; if_plays means his manager "
    "activates him, dropping the weakest player if the roster is full."
)


@dataclass(frozen=True)
class Doubt:
    """A player who may or may not play, and the win chance each way."""

    player_id: int
    name: str
    side: Side
    status: str
    share_of_games: float
    back: dt.date  # first day available if he plays
    gone: dt.date  # the day after the matchup, if he does not
    if_plays: float
    if_out: float
    on_ir: bool  # counts for nothing until activated

    @property
    def swing(self) -> float:
        return abs(self.if_plays - self.if_out)

    @property
    def is_big(self) -> bool:
        return self.swing >= HIGH_CONFIDENCE_WIDTH

    def dates(self, plays: bool) -> dict[str, dt.date]:
        if self.on_ir and not plays:
            return {}  # already left out
        return {self.name.casefold(): self.back if plays else self.gone}

    def report(self) -> dict[str, Any]:
        plays, out = round(self.if_plays, 3), round(self.if_out, 3)
        return {
            "name": self.name,
            "side": self.side,
            "status": self.status,
            "share_of_games_assumed": round(self.share_of_games, 2),
            "win_chance_if_plays": plays,
            "win_chance_if_out": out,
            "gap": round(abs(plays - out), 3),
            **(
                {"on_injured_reserve": True, "earliest_return": self.back.isoformat()}
                if self.on_ir
                else {
                    "return_dates_if_plays": {self.name: self.back.isoformat()},
                    "return_dates_if_out": {self.name: self.gone.isoformat()},
                }
            ),
        }


def find_doubts(
    builder: OutlookBuilder,
    rosters: Mapping[Side, Sequence[EspnPlayer]],
    periods: Sequence[ScoringPeriod],
    win_chance: WinChance,
) -> tuple[Doubt, ...]:
    """Players whose availability moves the matchup, biggest swing first. Dates the caller set are settled."""
    calendar = builder.data.calendar
    found = []
    for side, roster in rosters.items():
        for player in roster:
            outlook, _ = builder.build(player)
            settled = (
                player.injuryStatus in HEALTHY_STATUSES or player.name.casefold() in builder.return_dates
            )
            if (settled and not outlook.on_ir) or not any(outlook.can_play(d) for d in periods):
                continue
            name = player.name.casefold()
            back = calendar.date_of(max(outlook.available_from, builder.today))
            gone = calendar.date_of(days_after(periods[-1], 1))
            found.append(
                Doubt(
                    player_id=player.playerId,
                    name=player.name,
                    side=side,
                    status=player.injuryStatus or "",
                    share_of_games=0.0 if outlook.on_ir else _share_of_games(outlook, periods),
                    back=back,
                    gone=gone,
                    if_plays=win_chance({name: back}, {player.playerId} if outlook.on_ir else ()),
                    if_out=win_chance({} if outlook.on_ir else {name: gone}, ()),
                    on_ir=outlook.on_ir,
                )
            )
    matter = [d for d in found if d.swing >= COIN_FLIP_GAP]
    return tuple(sorted(matter, key=lambda d: d.swing, reverse=True)[:MAX_PLAYERS_SHOWN])


def describe_doubts(doubts: Sequence[Doubt], win_chance: WinChance) -> dict[str, Any]:
    if not doubts:
        return {"players": []}
    return {
        "players": [d.report() for d in doubts],
        **(_extremes(doubts, win_chance) if len(doubts) > 1 else {}),
        "basis": BASIS,
    }


def _extremes(doubts: Sequence[Doubt], win_chance: WinChance) -> dict[str, float]:
    """The win chance if every doubt breaks the user's way, and if none does."""
    chances = []
    for plays in product((True, False), repeat=len(doubts)):
        dates: dict[str, dt.date] = {}
        for doubt, does in zip(doubts, plays, strict=True):
            dates |= doubt.dates(does)
        activated = {d.player_id for d, does in zip(doubts, plays, strict=True) if does and d.on_ir}
        chances.append(win_chance(dates, activated))
    chances += [c for d in doubts for c in (d.if_plays, d.if_out)]
    return {"best_case": round(max(chances), 3), "worst_case": round(min(chances), 3)}


def with_dates(builder: OutlookBuilder, dates: ReturnDates) -> OutlookBuilder:
    return replace(builder, return_dates={**builder.return_dates, **dates})


def activate(
    players: Sequence[PlayerOutlook], player_ids: Collection[int], roster_spots: int
) -> tuple[PlayerOutlook, ...]:
    """Take players off injured reserve, dropping the weakest others if the roster is then too big."""
    if not any(p.player_id in player_ids for p in players):
        return tuple(players)  # the other team's move
    moved = [replace(p, on_ir=False) if p.player_id in player_ids else p for p in players]
    active = [p for p in moved if not p.on_ir]
    excess = max(len(active) - roster_spots, 0)
    others = sorted((p for p in active if p.player_id not in player_ids), key=lambda p: p.value)
    dropped = {p.player_id for p in others[:excess]}
    return tuple(p for p in moved if p.player_id not in dropped)


def _share_of_games(outlook: PlayerOutlook, periods: Sequence[ScoringPeriod]) -> float:
    """Expected games played, out of those scheduled in ``periods``."""
    scheduled = outlook.game_periods & set(periods)
    playable = {d for d in scheduled if outlook.can_play(d)}
    games = sorted(d for d in outlook.game_periods if outlook.can_play(d) and d <= max(playable))
    played, _ = games_played_moments(games, playable, outlook.missed_games)
    return played / len(scheduled)
