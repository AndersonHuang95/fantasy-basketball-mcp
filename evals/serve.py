"""The real MCP server, answering from one eval's fake league. ``run.py`` starts it; nothing contacts ESPN."""

import importlib
import pkgutil
import sys

import fantasy_basketball_mcp
from fantasy_basketball_mcp import server
from situations import SITUATIONS, Situation


def install(situation: Situation) -> None:
    """Replace the league and the clock."""
    for module in pkgutil.iter_modules(fantasy_basketball_mcp.__path__):
        if not module.name.startswith("__"):
            loaded = importlib.import_module(f"fantasy_basketball_mcp.{module.name}")
            if hasattr(loaded, "now_eastern"):
                loaded.now_eastern = lambda: situation.now
    server._cache.get = lambda: situation.data


if __name__ == "__main__":
    install(SITUATIONS[sys.argv[1]]())
    server.mcp.run()
