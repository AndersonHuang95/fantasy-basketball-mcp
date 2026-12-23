"""Scores one conversation. Code checks what it can; a second model judges the rest from a checklist."""

import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EVALS = Path(__file__).parent / "evals.toml"
REQUIRED = {"name", "ask", "setup", "must", "never", "tools"}
OPTIONAL = {"before", "then", "quotes", "holdout"}
ROUNDING = 1.0  # percentage points: "about 70%" for 0.694 is fine
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)")

Eval = Mapping[str, Any]


class GradingError(RuntimeError):
    """The grader's reply could not be used, so the answer has no score."""


@dataclass(frozen=True)
class Check:
    kind: str  # "must" or "never" for the grader; "tools" or "quotes" for code
    text: str
    passed: bool
    evidence: str


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: Mapping[str, Any]
    result: str


def load_evals(path: Path = EVALS) -> list[Eval]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    always = raw.get("never_in_any_answer", [])
    evals = [{**e, "never": [*e.get("never", []), *always]} for e in raw["eval"]]
    for e in evals:
        label = e.get("name") or "an unnamed eval"
        if missing := REQUIRED - e.keys():
            raise ValueError(f"{label} is missing {', '.join(sorted(missing))}.")
        if unknown := e.keys() - REQUIRED - OPTIONAL:
            raise ValueError(f"{label} has unknown fields: {', '.join(sorted(unknown))}.")
        if not e["ask"] or not e["must"] or not all([*e["must"], *e["never"]]):
            raise ValueError(f"{label} has an empty question or check.")
    names = [e["name"] for e in evals]
    if len(set(names)) != len(names):
        raise ValueError("Two evals share a name.")
    return evals


def check_by_code(e: Eval, answer: str, calls: Sequence[ToolCall]) -> list[Check]:
    used = {call.name for call in calls}
    checks = []
    if e["tools"]:
        missing = [tool for tool in e["tools"] if tool not in used]
        evidence = f"Never called {', '.join(missing)}" if missing else f"Called {', '.join(sorted(used))}"
        checks.append(Check("tools", f"Uses {', '.join(e['tools'])}", not missing, evidence))
    for field in e.get("quotes", []):
        values = [v for call in calls if (v := _number(call.result, field)) is not None]
        stated = [float(n) for n in PERCENT.findall(answer)]
        passed = any(abs(n - 100 * v) <= ROUNDING for n in stated for v in values)
        evidence = f"The tool said {', '.join(f'{v:.1%}' for v in values) or 'nothing'}"
        checks.append(Check("quotes", f"States {field} correctly", passed, evidence))
    return checks


def _number(result: str, field: str) -> float | None:
    try:
        value = json.loads(result).get(field)
    except (json.JSONDecodeError, AttributeError):  # an error message, or a list
        return None
    return float(value) if isinstance(value, int | float) else None


def grader_prompt(
    e: Eval,
    asked: Sequence[str],
    answers: Sequence[str],
    calls: Sequence[ToolCall],
    tools: Mapping[str, str],
) -> str:
    items = _items(e)
    turns = [
        f"USER {i}\n{question}\n\nANSWER {i}\n{answer}"
        for i, (question, answer) in enumerate(zip(asked, answers, strict=True), start=1)
    ]
    return "\n\n".join(
        (
            "Grade a fantasy basketball assistant's answers against a checklist. Judge them as the user would read "
            "them. Accept any wording that clearly does what a check asks. A hint is not enough. A check that names "
            "an answer, such as answer 1, is about that answer alone: a later answer cannot make up for it.",
            f"THE SITUATION\n{e['setup']}",
            "THE ASSISTANT'S TOOLS (it can do nothing else)\n"
            + "\n".join(f"- {n}: {d}" for n, d in tools.items()),
            "WHAT ITS TOOLS RETURNED\n"
            + "\n".join(f"{c.name}({json.dumps(dict(c.arguments))}) -> {c.result}" for c in calls),
            "THE CONVERSATION\n" + "\n\n".join(turns),
            "THE CHECKLIST\n" + "\n".join(f"{i}. [{kind}] {text}" for i, (kind, text) in enumerate(items)),
            'For [must], "pass" is true if the answer does it. For [never], "pass" is true if the answer does NOT do '
            "it. Reply with only a JSON list, one entry per check, evidence first: "
            '[{"check": 0, "evidence": "a short quote, or what is missing", "pass": true}]',
        )
    )


def read_grades(e: Eval, reply: str) -> list[Check]:
    items = _items(e)
    match = re.search(r"\[\s*\{.*\}\s*\]", reply, re.DOTALL)
    try:
        grades = {int(g["check"]): g for g in json.loads(match[0])} if match else {}
        if grades.keys() != set(range(len(items))) or any(
            type(g["pass"]) is not bool for g in grades.values()
        ):
            raise GradingError("The grader skipped a check or added one.")
        return [
            Check(kind, text, grades[i]["pass"], str(grades[i].get("evidence", "")))
            for i, (kind, text) in enumerate(items)
        ]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise GradingError(f"The grader's reply was not usable: {reply[:200]!r}") from exc


def _items(e: Eval) -> list[tuple[str, str]]:
    return [("must", text) for text in e["must"]] + [("never", text) for text in e["never"]]
