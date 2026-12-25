"""Command line: run the server (default), or ``setup`` / ``doctor`` / ``logout``."""

import argparse
import getpass
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TypeVar

from espn_api.requests.espn_requests import ESPNAccessDenied

from . import brief_store
from .config import (
    APP_NAME,
    Config,
    ConfigError,
    config_path,
    default_season,
    delete_secrets,
    load,
    normalize_espn_s2,
    normalize_swid,
    save,
)
from .espn import LeagueData, LeagueError, fetch_league

HOST_KEY = "fantasy-basketball"
MANAGED_ENV = ("ESPN_LEAGUE_ID", "ESPN_TEAM_ID", "ESPN_S2", "ESPN_SWID")

COOKIE_HELP = """
This league is private, so ESPN needs your login cookies. In a browser where you are signed in:
  1. Open fantasy.espn.com and press F12 (Mac: Option+Command+I).
  2. Chrome/Edge: Application tab. Firefox/Safari: Storage tab. Then Cookies > espn.com.
  3. Copy the values of `espn_s2` and `SWID`.
They are stored in your system keychain, never in a file, and typing stays hidden.
"""

ACCESS_DENIED_HELP = """
ESPN refused that login and does not say why. The usual reasons:
  - A cookie was copied incompletely, or the two came from different logins.
  - The login expired. Sign out of ESPN in your browser, sign in again, then copy both again.
  - That ESPN account is not a member of this league.
"""

MAX_ATTEMPTS = 3
T = TypeVar("T")
Ask = Callable[[str], str]


def parse_league_url(text: str) -> tuple[int, int | None]:
    """``(league_id, team_id)`` from an ESPN URL or a bare league id."""
    text = text.strip()
    if text.isdigit():
        return int(text), None
    league = re.search(r"[?&]leagueId=(\d+)", text)
    if not league:
        raise ConfigError("No leagueId found. Paste the address of your league page on fantasy.espn.com.")
    team = re.search(r"[?&]teamId=(\d+)", text)
    return int(league.group(1)), int(team.group(1)) if team else None


def detect_team(data: LeagueData, swid: str | None) -> int | None:
    """Find the signed-in user's team: ESPN identifies owners by SWID."""
    if not swid:
        return None
    for team in data.league.teams:
        if any(str(owner.get("id", "")).casefold() == swid.casefold() for owner in team.owners):
            return team.team_id
    return None


# --------------------------------------------------------------------------- #
# Claude Desktop                                                              #
# --------------------------------------------------------------------------- #


def claude_desktop_config_path() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "Claude" / "claude_desktop_config.json"


def launch_command() -> dict[str, Any]:
    """How a host should start this server.

    Uses absolute paths because desktop apps do not inherit the shell's PATH.
    """
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "pyproject.toml").exists():
        return {
            "command": shutil.which("uv") or "uv",
            "args": ["run", "--directory", str(checkout), APP_NAME],
        }
    return {"command": shutil.which("uvx") or "uvx", "args": [APP_NAME]}


def with_server_entry(config: Mapping[str, Any], launch: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of a host config with our entry added and old plaintext cookies removed."""
    servers = dict(config.get("mcpServers") or {})
    existing = dict(servers.get(HOST_KEY) or {})
    env = {k: v for k, v in (existing.pop("env", None) or {}).items() if k not in MANAGED_ENV}
    entry = {**existing, **launch, **({"env": env} if env else {})}
    return {**config, "mcpServers": {**servers, HOST_KEY: entry}}


def read_host_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Could not read {path}; left it unchanged.") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} is not a JSON object; left it unchanged.")
    return data


def write_host_config(path: Path, config: Mapping[str, Any]) -> None:
    """Replace the file atomically so a crash cannot leave it half-written."""
    path = path.resolve()  # keep a symlinked config a symlink
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        if path.exists():
            shutil.copymode(path, temp)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- #
# Commands                                                                    #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Prompts:
    """Injected so tests can drive the wizard."""

    ask: Ask = input
    ask_secret: Ask = getpass.getpass

    def confirm(self, question: str) -> bool:
        return self.ask(f"{question} [Y/n] ").strip().casefold() in ("", "y", "yes")


def _existing_env(host_config: Mapping[str, Any]) -> dict[str, str]:
    entry = (host_config.get("mcpServers") or {}).get(HOST_KEY) or {}
    return {k: v for k, v in (entry.get("env") or {}).items() if k in MANAGED_ENV and v}


def _ask_until_valid(ask: Ask, question: str, parse: Callable[[str], T]) -> T:
    """Explain a bad answer and ask again instead of ending the wizard."""
    for _ in range(MAX_ATTEMPTS):
        try:
            return parse(ask(question))
        except ConfigError as exc:
            print(f"  {exc} Try again.")
    raise ConfigError("Too many invalid answers. Run setup again when you have the right value.")


def _ask_cookies(prompts: Prompts) -> tuple[str, str]:
    espn_s2 = _ask_until_valid(prompts.ask_secret, "Paste espn_s2 (hidden), then Enter: ", normalize_espn_s2)
    print(f"  Received {len(espn_s2)} characters.")
    swid = _ask_until_valid(prompts.ask_secret, "Paste SWID (hidden), then Enter: ", normalize_swid)
    print("  Received, format looks right.")
    return espn_s2, swid


def _saved_login(prompts: Prompts, previous: Mapping[str, str]) -> tuple[str, str] | None:
    """The plaintext login from an older Claude Desktop entry, if still usable."""
    if not (previous.get("ESPN_S2") and previous.get("ESPN_SWID")):
        return None
    if not prompts.confirm("Found an ESPN login in your Claude Desktop config. Move it to the keychain?"):
        return None
    try:
        return normalize_espn_s2(previous["ESPN_S2"]), normalize_swid(previous["ESPN_SWID"])
    except ConfigError:
        print("That saved login is not valid, so a new one is needed.")
        return None


def _try_fetch(config: Config) -> LeagueData | None:
    """The league, or None if ESPN refuses access. Other failures propagate."""
    try:
        return fetch_league(config)
    except LeagueError as exc:
        if isinstance(exc.__cause__, ESPNAccessDenied):
            return None
        raise


def _connect(config: Config, prompts: Prompts, previous: Mapping[str, str]) -> tuple[Config, LeagueData]:
    """Try without a login first, so public leagues never see the cookie step."""
    print("Checking the league with ESPN...")
    if data := _try_fetch(config):
        return config, data
    login = _saved_login(prompts, previous)
    if login is None:
        print(COOKIE_HELP)
    for _ in range(MAX_ATTEMPTS):
        espn_s2, swid = login or _ask_cookies(prompts)
        login = None
        private = replace(config, espn_s2=espn_s2, swid=swid)
        print("Signing in to ESPN...")
        if data := _try_fetch(private):
            return private, data
        print(ACCESS_DENIED_HELP)
    raise ConfigError("ESPN still refused access. Nothing was saved.")


def _choose_team(data: LeagueData, prompts: Prompts, suggested: int | None) -> int:
    teams = {t.team_id: t.team_name for t in data.league.teams}
    if suggested in teams:
        print(f"Your team: {teams[suggested]}")
        return suggested
    for team_id, name in teams.items():
        print(f"  {team_id:>3}  {name}")

    def parse(answer: str) -> int:
        if not answer.strip().isdigit() or int(answer) not in teams:
            raise ConfigError("That is not one of the team numbers listed.")
        return int(answer)

    return _ask_until_valid(prompts.ask, "Your team's number: ", parse)


def run_setup(prompts: Prompts | None = None, host_path: Path | None = None) -> None:
    prompts = prompts or Prompts()
    host_path = host_path or claude_desktop_config_path()
    host_config = read_host_config(host_path)
    previous = _existing_env(host_config)

    saved_league = previous.get("ESPN_LEAGUE_ID", "")
    hint = f" [Enter to keep league {saved_league}]" if saved_league else ""
    league_id, url_team = _ask_until_valid(
        prompts.ask,
        f"Paste your ESPN league URL{hint}: ",
        lambda answer: parse_league_url(answer.strip() or saved_league),
    )
    config, data = _connect(Config(league_id=league_id, year=default_season()), prompts, previous)
    print(f"Connected to {data.league.settings.name.strip()}.")

    # The SWID proves ownership; a teamId in the URL may be a rival's page.
    team_id = _choose_team(data, prompts, detect_team(data, config.swid) or url_team)
    path = save(replace(config, team_id=team_id))
    print(f"Saved settings to {path}" + (" and your login to the system keychain." if config.swid else "."))

    if prompts.confirm(f"Update Claude Desktop ({host_path})?"):
        # Read again: Claude Desktop may have saved changes while we were prompting.
        write_host_config(host_path, with_server_entry(read_host_config(host_path), launch_command()))
        print("Done. Restart Claude Desktop to use it.")
    else:
        print("For other hosts, add this server entry:")
        print(json.dumps({"mcpServers": {HOST_KEY: launch_command()}}, indent=2))
        if previous.get("ESPN_S2"):
            print(f"Note: your ESPN login is still in plain text in {host_path}.")


def run_doctor() -> None:
    """Check configuration and ESPN access without revealing the login."""
    config = load()
    data = fetch_league(config)
    team = data.league.get_team_data(config.team_id) if config.team_id is not None else None
    print(f"OK    League: {data.league.settings.name.strip()} ({config.year} season)")
    print(f"OK    Access: {'private, signed in' if config.espn_s2 else 'public'}")
    print(f"{'OK  ' if team else 'WARN'}  Team: {team.team_name if team else 'not set; run setup'}")
    print(f"OK    Categories: {', '.join(data.categories)}")
    if data.unsupported_categories:
        print(f"WARN  Not modelled: {', '.join(data.unsupported_categories)}")


def run_logout() -> None:
    delete_secrets()
    config_path().unlink(missing_ok=True)
    brief_store.delete()
    print("Removed saved league settings, morning briefs and ESPN login.")


def run_server() -> None:
    from .server import mcp  # imported late so CLI commands start quickly

    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", force=True
    )
    mcp.run(transport="stdio")


COMMANDS: dict[str, tuple[Callable[[], None], str]] = {
    "serve": (run_server, "run the MCP server over stdio (default)"),
    "setup": (run_setup, "connect your ESPN league"),
    "doctor": (run_doctor, "check the saved configuration against ESPN"),
    "logout": (run_logout, "delete saved settings and login"),
}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog=APP_NAME, description="ESPN fantasy basketball MCP server")
    commands = parser.add_subparsers(dest="command")
    for name, (_, summary) in COMMANDS.items():
        commands.add_parser(name, help=summary)
    command = parser.parse_args(argv).command or "serve"
    try:
        COMMANDS[command][0]()
    except (ConfigError, LeagueError) as exc:
        sys.exit(f"Error: {exc}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")
