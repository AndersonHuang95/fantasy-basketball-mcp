"""What the morning brief remembers, so the next day's can say what changed.

One small file beside the saved settings, with two days per team: today's and the latest one before it.
Keeping both means a second brief on the same day still compares with the earlier day. A missing or damaged
file only costs the comparison, so nothing here stops a brief.
"""

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import Config, config_path

log = logging.getLogger("fantasy-basketball-mcp")

FILE_NAME = "briefs.json"
DAYS_KEPT = 2


@dataclass(frozen=True)
class PlayerThen:
    name: str
    status: str
    back: str | None  # ESPN's return date, YYYY-MM-DD


@dataclass(frozen=True)
class Snapshot:
    """One day's league, as far as the brief cares."""

    date: str  # YYYY-MM-DD, by the league's calendar
    matchup_period: int
    opponent_id: int
    win_chance: float
    categories: Mapping[str, float]  # chance of winning each
    mine: Mapping[int, PlayerThen]  # by player id
    theirs: Mapping[int, PlayerThen]


def path() -> Path:
    return config_path().with_name(FILE_NAME)


def team_key(config: Config, team_id: int) -> str:
    return f"{config.league_id}-{config.year}-{team_id}"


def load_before(key: str, date: str) -> Snapshot | None:
    """The latest snapshot from a day before ``date``."""
    earlier = [s for s in _parse(_read().get(key)) if s.date < date]
    return max(earlier, key=lambda s: s.date, default=None)


def save(key: str, snapshot: Snapshot) -> bool:
    """Add today's snapshot, replacing an earlier one from the same day. False if it could not be written."""
    teams = _read()
    others = [s for s in _parse(teams.get(key)) if s.date != snapshot.date]
    kept = sorted((*others, snapshot), key=lambda s: s.date)[-DAYS_KEPT:]
    try:
        _write({"teams": {**teams, key: [asdict(s) for s in kept]}})
    except OSError as exc:
        log.warning("Could not save the morning brief (%s)", type(exc).__name__)
        return False
    return True


def delete() -> None:
    path().unlink(missing_ok=True)


def _read() -> dict[str, Any]:
    try:
        teams = json.loads(path().read_text(encoding="utf-8"))["teams"]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("Ignoring a damaged %s (%s)", FILE_NAME, type(exc).__name__)
        return {}
    return teams if isinstance(teams, dict) else {}


def _parse(raw: Any) -> list[Snapshot]:
    try:
        return [_snapshot(s) for s in raw or ()]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        log.warning("Ignoring damaged entries in %s (%s)", FILE_NAME, type(exc).__name__)
        return []


def _snapshot(raw: Mapping[str, Any]) -> Snapshot:
    def players(side: str) -> dict[int, PlayerThen]:
        return {int(i): PlayerThen(p["name"], p["status"], p["back"]) for i, p in raw[side].items()}

    return Snapshot(
        date=str(raw["date"]),
        matchup_period=int(raw["matchup_period"]),
        opponent_id=int(raw["opponent_id"]),
        win_chance=float(raw["win_chance"]),
        categories={c: float(v) for c, v in raw["categories"].items()},
        mine=players("mine"),
        theirs=players("theirs"),
    )


def _write(content: Mapping[str, Any]) -> None:
    """Write beside the file, then swap it in, so a crash cannot leave half a file."""
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=FILE_NAME)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(content, file)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
