"""Past seasons as the scripts see them: what had happened by a given day, and nothing later."""

import argparse
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fantasy_basketball_mcp.constants import CATEGORIES, RATIO_CATS
from fantasy_basketball_mcp.valuation import per_game

DATA = Path(__file__).parent / "data"  # gitignored: it holds your league's lineups and results
BENCH_SLOTS = frozenset({12, 13})  # ESPN's ids for the bench and injured reserve
IR_SLOT = 13
MEASURED_ON = frozenset({2024, 2025, 2026})  # seasons behind the settings in constants.py

# ESPN's number for each stat.
STAT_IDS = {
    "PTS": "0", "BLK": "1", "STL": "2", "AST": "3", "REB": "6", "TO": "11", "FGM": "13", "FGA": "14",
    "FTM": "15", "FTA": "16", "3PM": "17", "MIN": "40",
}  # fmt: skip
CATEGORY_IDS = {c: STAT_IDS[c] for c in CATEGORIES if c in STAT_IDS} | {"FG%": "19", "FT%": "20"}

Box = dict[str, float]


@dataclass(frozen=True)
class Player:
    slots: frozenset[int]
    projected: Box | None  # ESPN's preseason averages
    games: dict[int, Box]  # day -> box score; zero minutes means they sat out


@dataclass(frozen=True)
class League:
    slot_counts: dict[int, int]
    categories: tuple[str, ...]
    matchup_days: dict[int, list[int]]  # regular season only
    matchups: list[dict[str, Any]]
    lineups: dict[int, dict[int, list[tuple[int, int]]]]  # day -> team -> (player, slot)


@lru_cache
def players(season: int) -> dict[int, Player]:
    return {
        int(pid): Player(frozenset(p["slots"]), p["projected"], {day: box for day, box in p["games"]})
        for pid, p in _read(f"players-{season}.json").items()
    }


@lru_cache
def league(season: int) -> League:
    raw = _read(f"league-{season}.json")
    return League(
        slot_counts={int(slot): n for slot, n in raw["slot_counts"].items()},
        categories=tuple(raw["categories"]),
        matchup_days={int(mp): days for mp, days in raw["matchup_days"].items()},
        matchups=raw["matchups"],
        lineups={
            int(day): {int(team): [(p, s) for p, s in roster] for team, roster in teams.items()}
            for day, teams in raw["lineups"].items()
        },
    )


def downloaded_seasons(kind: str) -> list[int]:
    seasons = sorted(int(path.stem.split("-")[1]) for path in DATA.glob(f"{kind}-*.json"))
    if not seasons:
        raise SystemExit(f"No {kind} data yet. Run backtest/download.py first.")
    return seasons


def seasons_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--seasons", type=int, nargs="+", help="Only these. Default: every downloaded season."
    )


def chosen_seasons(kind: str, wanted: list[int] | None) -> list[int]:
    downloaded = downloaded_seasons(kind)
    if missing := sorted(set(wanted or []) - set(downloaded)):
        raise SystemExit(f"No {kind} data for {missing}. Run backtest/download.py first.")
    return sorted(set(wanted)) if wanted else downloaded


def seasons_from_command_line(kind: str, description: str | None) -> list[int]:
    parser = argparse.ArgumentParser(
        description=description, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    seasons_option(parser)
    return chosen_seasons(kind, parser.parse_args().seasons)


def _read(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def known_rates(player: Player, today: int) -> Box | None:
    """The app's own "blend" average, from games before ``today`` only."""
    before = [(day, box) for day, box in player.games.items() if day < today and box["MIN"] > 0]
    stats = {
        "0_total": _split([box for _, box in before]),
        **{f"0_last_{n}": _split([box for day, box in before if day >= today - n]) for n in (30, 15, 7)},
        "0_projected": {"avg": player.projected},
    }
    return per_game(SimpleNamespace(year=0, stats=stats), "blend")


def _split(boxes: list[Box]) -> dict[str, Any]:
    return {"avg": average(boxes), "total": {"GP": len(boxes)}}


def average(boxes: list[Box]) -> Box | None:
    return {stat: sum(b[stat] for b in boxes) / len(boxes) for stat in STAT_IDS} if boxes else None


def missed_in_a_row(player: Player, today: int) -> int:
    streak = 0
    for day in sorted((d for d in player.games if d < today), reverse=True):
        if player.games[day]["MIN"] > 0:
            break
        streak += 1
    return streak


def add_up(boxes: list[Box]) -> Box:
    """Category totals, including shooting percentages."""
    total = {stat: sum(b[stat] for b in boxes) for stat in STAT_IDS}
    for cat, (made, attempted) in RATIO_CATS.items():
        total[cat] = total[made] / total[attempted] if total[attempted] else 0.0
    return total


def scored(season: int, team: int, days: list[int]) -> Box:
    """What a team's starters really produced on ``days``."""
    logs, lineups = players(season), league(season).lineups
    return add_up(
        [
            logs[pid].games[day]
            for day in days
            for pid, slot in lineups[day].get(team, [])
            if slot not in BENCH_SLOTS and pid in logs and day in logs[pid].games
        ]
    )
