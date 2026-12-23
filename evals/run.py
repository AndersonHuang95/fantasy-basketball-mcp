"""Ask Claude every question in evals.toml and grade the answers.

    uv run python evals/run.py                      3 runs of each eval, without the held-out ones
    uv run python evals/run.py --all --runs 5       before a release
    uv run python evals/run.py --only hot-streak    while fixing something

Needs the ``claude`` command. Runs count toward your plan, or are billed if you use an API key.
"""

import argparse
import asyncio
import datetime as dt
import itertools
import json
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypeVar

from claude_cli import ClaudeError, Reply, ask
from fantasy_basketball_mcp import server
from grading import Check, Eval, GradingError, check_by_code, grader_prompt, load_evals, read_grades
from situations import SITUATIONS

MODEL = GRADER = "claude-sonnet-5-5"
RESULTS = Path(__file__).parent / "results"  # gitignored
AT_ONCE = 12
ATTEMPTS = 2
T = TypeVar("T")


@dataclass(frozen=True)
class Outcome:
    name: str
    run: int
    holdout: bool
    asked: tuple[str, ...]
    answers: tuple[str, ...]
    calls: tuple[dict, ...]
    checks: tuple[Check, ...]
    cost: float
    error: str | None = None  # nothing was graded

    @property
    def passed(self) -> bool:
        return not self.error and all(c.passed for c in self.checks)


def run_once(e: Eval, run: int, model: str, grader: str, tools: Mapping[str, str]) -> Outcome:
    situation = SITUATIONS[e["name"]]()
    e = with_names(e, situation.names)
    asked = (*e.get("before", []), e["ask"], *e.get("then", []))
    system = (
        "You are Claude, a helpful assistant chatting with a user in a desktop app. "
        f"The current date and time is {situation.now:%A, %B %d, %Y, %I:%M %p} ET."
    )
    serve = [sys.executable, str(Path(__file__).with_name("serve.py")), e["name"]]
    reply, checks, cost = Reply((), (), 0.0), (), 0.0
    try:
        reply = _retry(lambda: ask(asked, model, system, serve))
        cost = reply.cost
        prompt = grader_prompt(e, asked, reply.answers, reply.calls, tools)

        def grade() -> tuple[list[Check], float]:
            graded = ask([prompt], grader, "You are a careful, literal grader.")
            return read_grades(e, graded.text), graded.cost

        judged, grading_cost = _retry(grade)
        checks = (*check_by_code(e, "\n\n".join(reply.answers), reply.calls), *judged)
        cost += grading_cost
        error = None
    except (ClaudeError, GradingError) as exc:
        error = str(exc)
    calls = tuple(asdict(c) for c in reply.calls)
    return Outcome(e["name"], run, bool(e.get("holdout")), asked, reply.answers, calls, checks, cost, error)


def with_names(e: Eval, names: Mapping[str, str]) -> Eval:
    """Fill in the players' names wherever the eval mentions them."""

    def fill(text: str) -> str:
        return text.format(**names)

    lists = {k: [fill(t) for t in e[k]] for k in ("before", "then", "must", "never") if k in e}
    return {**e, **lists, "ask": fill(e["ask"]), "setup": fill(e["setup"])}


def _retry(attempt: Callable[[], T]) -> T:
    for _ in range(ATTEMPTS - 1):
        try:
            return attempt()
        except (ClaudeError, GradingError) as exc:
            print(f"  trying again: {exc}", file=sys.stderr)
    return attempt()


def describe_tools() -> dict[str, str]:
    """What each tool does and which options it takes, so the grader knows what is possible."""
    described = {}
    for tool in asyncio.run(server.mcp.list_tools()):
        options = [
            f"{name} ({o.get('description', '')})" for name, o in tool.inputSchema["properties"].items()
        ]
        described[tool.name] = f"{tool.description} Options: {'; '.join(options) or 'none'}"
    return described


def report(outcomes: Sequence[Outcome]) -> str:
    """Held-out failures are counted but not shown, so nobody tunes against them by accident."""
    graded = [o for o in outcomes if not o.error]
    by_eval: dict[str, list[Outcome]] = defaultdict(list)
    for o in graded:
        by_eval[o.name].append(o)
    rows = [f"{'Eval':30}{'Runs passed':>12}{'Checks passed':>15}"]
    for name, group in by_eval.items():
        checks = [c for o in group for c in o.checks]
        held = "  held out" if group[0].holdout else ""
        rows.append(
            f"{name:30}{_share(o.passed for o in group):>12}{_share(c.passed for c in checks):>15}{held}"
        )
    for label, held_out in (("All but held out", False), ("Held out", True)):
        group = [o for o in graded if o.holdout == held_out]
        if group:
            checks = _share(c.passed for o in group for c in o.checks)
            rows.append(f"{label:30}{_share(o.passed for o in group):>12}{checks:>15}")
    failed = defaultdict(list)
    for o in graded:
        for c in o.checks:
            if not c.passed and not o.holdout:
                failed[o.name, c.kind, c.text].append(f"run {o.run}: {c.evidence}")
    if failed:
        rows.append("\nFailed checks, most often first")
    for (name, kind, text), evidence in sorted(failed.items(), key=lambda item: -len(item[1])):
        rows.append(f"- {name}, {len(evidence)} of {len(by_eval[name])}: [{kind}] {text}")
        rows += [f"    {row}" for row in evidence]
    rows += [f"No score for {o.name} run {o.run}: {o.error}" for o in outcomes if o.error]
    rows.append(f"\nCost at API prices: ${sum(o.cost for o in outcomes):.2f}")
    return "\n".join(rows)


def _share(passed: object) -> str:
    values = list(passed)  # type: ignore[call-overload]
    return f"{sum(values)}/{len(values)}"


def choose(evals: Sequence[Eval], only: Sequence[str] | None, everything: bool) -> list[Eval]:
    if unknown := set(only or []) - {e["name"] for e in evals}:
        raise SystemExit(f"No eval called {', '.join(sorted(unknown))}.")
    if only:
        return [e for e in evals if e["name"] in only]
    return [e for e in evals if everything or not e.get("holdout")]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--runs", type=int, default=3, help="Times to ask each question. Answers vary.")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="Just these evals.")
    parser.add_argument("--all", action="store_true", help="Include the held-out evals.")
    parser.add_argument("--model", default=MODEL, help="Who answers.")
    parser.add_argument("--grader", default=GRADER, help="Who grades.")
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be at least 1.")
    evals = choose(load_evals(), args.only, args.all)
    tools = describe_tools()
    started = dt.datetime.now()
    jobs = list(itertools.product(evals, range(1, args.runs + 1)))
    print(f"{len(jobs)} runs: {args.model}, graded by {args.grader}\n")
    with ThreadPoolExecutor(AT_ONCE) as pool:
        outcomes = list(pool.map(lambda job: run_once(*job, args.model, args.grader, tools), jobs))
    RESULTS.mkdir(exist_ok=True)
    saved = RESULTS / f"{started:%Y-%m-%d-%H%M%S}.json"
    details = {"model": args.model, "grader": args.grader, "outcomes": [asdict(o) for o in outcomes]}
    saved.write_text(json.dumps(details, indent=1), encoding="utf-8")
    print(report(outcomes), f"\nEvery answer is in {saved}", sep="\n")


if __name__ == "__main__":
    main()
