"""The real MCP server, answering from one eval's fake league. ``run.py`` starts it; nothing contacts ESPN."""

import importlib
import os
import pkgutil
import sys
import tempfile

import fantasy_basketball_mcp
from fake_league import MY_TEAM
from fantasy_basketball_mcp import brief_store, server
from situations import SITUATIONS, Situation


def install(situation: Situation) -> None:
    """Replace the league and the clock."""
    for module in pkgutil.iter_modules(fantasy_basketball_mcp.__path__):
        if not module.name.startswith("__"):
            loaded = importlib.import_module(f"fantasy_basketball_mcp.{module.name}")
            if hasattr(loaded, "now_eastern"):
                loaded.now_eastern = lambda: situation.now
    server._cache.get = lambda: situation.data
    if situation.last_brief:
        brief_store.save(brief_store.team_key(situation.data.config, MY_TEAM), situation.last_brief)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as empty:  # never the real saved settings or briefs
        os.environ.update(XDG_CONFIG_HOME=empty, APPDATA=empty)
        install(SITUATIONS[sys.argv[1]]())
        server.mcp.run()
