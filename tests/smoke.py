"""Start the installed package as an MCP host would. Run by release.yml, not by pytest."""

import asyncio
import os
import sys
import tempfile
from importlib.metadata import version

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> None:
    with tempfile.TemporaryDirectory() as empty:  # no saved settings, like a first install
        env = {k: v for k, v in os.environ.items() if not k.startswith("ESPN_")}
        env |= {"XDG_CONFIG_HOME": empty, "APPDATA": empty}
        params = StdioServerParameters(command=sys.executable, args=["-m", "fantasy_basketball_mcp"], env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            info = (await client.initialize()).serverInfo
            tools = (await client.list_tools()).tools
            unconfigured = await client.call_tool("get_standings", {})
    assert info.version == version("fantasy-basketball-mcp")
    assert len(tools) == 11
    assert "setup" in unconfigured.content[0].text
    print(f"{info.name} {info.version}: {len(tools)} tools")


asyncio.run(main())
