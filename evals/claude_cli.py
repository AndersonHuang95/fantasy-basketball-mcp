"""Talks to Claude through the ``claude`` command, which uses your own login or API key.

Each conversation starts clean: no built-in tools, settings, memory or other MCP servers.
"""

import json
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from grading import ToolCall

TIMEOUT_SECONDS = 240
SERVER = "fantasy-basketball"
CLEAN = (
    "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
    "--no-session-persistence", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
)  # fmt: skip


class ClaudeError(RuntimeError):
    """Claude gave no answer, which says nothing about whether the answer would be good."""


@dataclass(frozen=True)
class Reply:
    answers: tuple[str, ...]  # one per message
    calls: tuple[ToolCall, ...]  # from the whole conversation
    cost: float  # at API prices, in dollars

    @property
    def text(self) -> str:
        """The last answer."""
        return self.answers[-1] if self.answers else ""


def ask(messages: Sequence[str], model: str, system: str, server_command: Sequence[str] = ()) -> Reply:
    """Send messages one at a time, waiting for each answer."""
    command = ["claude", "-p", "--model", model, "--system-prompt", system, *CLEAN]
    if server_command:
        server = {"command": server_command[0], "args": list(server_command[1:])}
        command += ["--mcp-config", json.dumps({"mcpServers": {SERVER: server}})]
        command += ["--allowedTools", f"mcp__{SERVER}"]
    with tempfile.TemporaryDirectory() as empty, tempfile.TemporaryFile("w+") as problems:
        # An empty folder leaves nothing nearby for Claude to pick up.
        with subprocess.Popen(  # noqa: S603 - fixed command, no shell
            command, cwd=empty, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=problems, text=True
        ) as claude:
            deadline = threading.Timer(TIMEOUT_SECONDS, claude.kill)
            deadline.start()
            try:
                output = "".join(_converse(claude, messages))
            except BrokenPipeError:  # it quit early; stderr says why
                output = ""
            finally:
                deadline.cancel()
        problems.seek(0)
        return read_events(output, problems.read(), len(messages))


def _converse(claude: subprocess.Popen[str], messages: Sequence[str]) -> Iterator[str]:
    """Claude merges messages that arrive together, so each one waits for the answer before it."""
    assert claude.stdin and claude.stdout  # noqa: S101 - for the type checker
    for text in messages:
        claude.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        claude.stdin.flush()
        for row in claude.stdout:
            yield row
            if row.startswith("{") and json.loads(row)["type"] == "result":
                break
    claude.stdin.close()
    yield from claude.stdout


def read_events(output: str, problems: str, expected: int) -> Reply:
    events = [json.loads(row) for row in output.splitlines() if row.startswith("{")]
    results = [e for e in events if e["type"] == "result"]
    if len(results) < expected or any(r.get("is_error") for r in results):
        raise ClaudeError(problems.strip()[-300:] or f"{len(results)} of {expected} messages got an answer.")
    blocks = [
        block
        for e in events
        if e["type"] in ("assistant", "user") and isinstance(e["message"]["content"], list)
        for block in e["message"]["content"]
    ]
    returned = {b["tool_use_id"]: _text(b["content"]) for b in blocks if b["type"] == "tool_result"}
    calls = tuple(
        ToolCall(b["name"].rsplit("__", 1)[-1], b["input"], returned.get(b["id"], ""))
        for b in blocks
        if b["type"] == "tool_use"
    )
    return Reply(tuple(r["result"] for r in results), calls, float(results[-1].get("total_cost_usd") or 0))


def _text(content: str | list[Mapping[str, Any]]) -> str:
    return content if isinstance(content, str) else "".join(part.get("text", "") for part in content)
