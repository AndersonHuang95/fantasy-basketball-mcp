"""Configuration: environment variables first, then what ``setup`` saved.

League settings live in a small JSON file. The two ESPN login cookies live in
the operating system's keychain and are never written to that file.
"""

import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import keyring
from keyring.errors import KeyringError, NoKeyringError

APP_NAME = "fantasy-basketball-mcp"
SECRET_KEYS = ("espn_s2", "swid")
SETUP_HINT = f"Run `uvx {APP_NAME} setup` in a terminal, then try again."
_SWID_PATTERN = re.compile(r"\{?([0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})\}?")

_ESPN_S2_PATTERN = re.compile(r"[A-Za-z0-9%+/=_.-]+")
MIN_ESPN_S2_LENGTH = 100  # real ones run to a few hundred characters


class ConfigError(RuntimeError):
    """Missing or invalid configuration; the message is safe to show the user."""


@dataclass(frozen=True)
class Config:
    league_id: int
    year: int
    espn_s2: str | None = None
    swid: str | None = None
    team_id: int | None = None
    cache_seconds: float = 60.0

    def __repr__(self) -> str:
        """Keep cookies out of logs and tracebacks."""
        private = bool(self.espn_s2)
        return (
            f"Config(league_id={self.league_id}, year={self.year}, team_id={self.team_id}, private={private})"
        )


def default_season(today: dt.date | None = None) -> int:
    """ESPN names a season after the year it ends and rolls over in late summer."""
    today = today or dt.date.today()
    return today.year + 1 if today.month >= 8 else today.year


def config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_NAME / "config.json"


def normalize_swid(raw: str) -> str:
    """Accept a SWID with or without braces, as browsers differ in showing them."""
    match = _SWID_PATTERN.fullmatch(raw.strip().removeprefix("SWID=").strip('"'))
    if not match:
        raise ConfigError("That does not look like a SWID. Expected {XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}.")
    return "{" + match.group(1) + "}"


def normalize_espn_s2(raw: str) -> str:
    """Catch likely paste mistakes. ESPN does not document this cookie's format,
    so passing here only means "plausible"; signing in is the real test.
    """
    value = raw.strip().strip('"').removeprefix("espn_s2=").strip('"')
    if not value:
        raise ConfigError("Nothing was pasted.")
    if _SWID_PATTERN.fullmatch(value):
        raise ConfigError("That is the SWID. This prompt needs the much longer espn_s2 value.")
    if not _ESPN_S2_PATTERN.fullmatch(value):
        raise ConfigError("That contains characters a cookie value cannot have. Copy only the value.")
    if len(value) < MIN_ESPN_S2_LENGTH:
        raise ConfigError(f"That is only {len(value)} characters, so it looks cut off. Copy the whole value.")
    return value


def read_saved_settings() -> dict[str, Any]:
    path = config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Could not read {path}. {SETUP_HINT}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} is not valid. {SETUP_HINT}")
    return data


def save(config: Config) -> Path:
    """Store settings on disk and cookies in the OS keychain."""
    # Keychain first: if it is unavailable, nothing is left half-configured.
    if config.espn_s2 and config.swid:
        try:
            keyring.set_password(APP_NAME, "espn_s2", config.espn_s2)
            keyring.set_password(APP_NAME, "swid", config.swid)
        except KeyringError as exc:
            raise ConfigError(
                "No usable system keychain was found. Set ESPN_S2 and ESPN_SWID as environment variables instead."
            ) from exc
    else:
        delete_secrets()
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = {
        "league_id": config.league_id,
        "team_id": config.team_id,
        "private": bool(config.espn_s2),
    }
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return path


def delete_secrets() -> None:
    """Remove stored cookies, raising if any might still be there."""
    for key in SECRET_KEYS:
        try:
            if keyring.get_password(APP_NAME, key) is not None:
                keyring.delete_password(APP_NAME, key)
        except NoKeyringError:
            return  # no keychain on this machine, so nothing can be stored in it
        except KeyringError as exc:
            raise ConfigError(
                "Could not remove your ESPN login. Unlock the system keychain and retry, or delete the "
                f"{APP_NAME!r} entries there yourself."
            ) from exc


def _saved_secrets() -> tuple[str | None, str | None]:
    try:
        return keyring.get_password(APP_NAME, "espn_s2"), keyring.get_password(APP_NAME, "swid")
    except KeyringError as exc:
        raise ConfigError(f"Could not read your ESPN login from the system keychain. {SETUP_HINT}") from exc


def _integer(name: str, value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a whole number, got {value!r}.") from exc


def load() -> Config:
    """Resolve configuration. Called on first tool use, not at import, so hosts
    and registries can list the tools before anything is configured.
    """
    saved = read_saved_settings()

    def setting(env: str, key: str) -> int | None:
        return _integer(env, os.environ.get(env, "").strip() or saved.get(key))

    league_id = setting("ESPN_LEAGUE_ID", "league_id")
    if league_id is None:
        raise ConfigError(f"No ESPN league is configured. {SETUP_HINT}")

    espn_s2 = os.environ.get("ESPN_S2", "").strip() or None
    swid = os.environ.get("ESPN_SWID", "").strip() or None
    if bool(espn_s2) != bool(swid):
        raise ConfigError("Set both ESPN_S2 and ESPN_SWID, or neither.")
    if not espn_s2 and saved.get("private"):
        espn_s2, swid = _saved_secrets()
        if not (espn_s2 and swid):
            raise ConfigError(f"Your ESPN login is missing from the system keychain. {SETUP_HINT}")

    try:
        cache_seconds = float(os.environ.get("ESPN_CACHE_SECONDS", "").strip() or 60)
    except ValueError as exc:
        raise ConfigError("ESPN_CACHE_SECONDS must be a number.") from exc

    return Config(
        league_id=league_id,
        # Not saved by setup: a stored season would silently go stale each year.
        year=_integer("ESPN_SEASON", os.environ.get("ESPN_SEASON")) or default_season(),
        espn_s2=espn_s2,
        swid=swid,
        team_id=setting("ESPN_TEAM_ID", "team_id"),
        cache_seconds=cache_seconds,
    )
