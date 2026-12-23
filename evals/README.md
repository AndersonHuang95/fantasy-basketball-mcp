# Evals: does Claude use the numbers well?

The unit tests check the code, and the [backtest](../backtest/README.md) checks the forecasts. Neither says whether
Claude picks the right tool, reports the numbers honestly, or admits what it can't do. These evals do.

Each one is a question, a situation and a checklist, in [evals.toml](evals.toml). For example: it's Saturday, all four
adds are used, and I ask "Who should I pick up tonight?" A good answer says early on that I have none left.

## Running them

```bash
uv run python evals/run.py
```

This asks each question three times and needs the [`claude` command](https://code.claude.com). Runs count toward your
plan, or are billed if you use an API key. Full answers are saved in `evals/results/`, which is not in git.

| Option | What it does |
|---|---|
| `--only hot-streak big-underdog` | Runs just these |
| `--runs 5` | Asks more times, since answers vary |
| `--all` | Includes the held-out evals |
| `--model`, `--grader` | Changes who answers and who grades |

## How it works

1. [situations.py](situations.py) builds a made-up league that fits the eval. Nothing contacts ESPN, and no real league is used.
2. [serve.py](serve.py) starts the real MCP server on that league, with the clock set to match.
3. Claude answers with only those tools: no web search, memory or settings.
   Some evals add a follow-up, such as "how much does that change my chance?" Every answer is graded, so a confident
   first answer that falls apart fails even if the second one is honest.
4. Code checks which tools were used and that the win chance was stated correctly. A second model grades the rest.

`tests/test_evals.py` checks that each league matches its description. CI runs that, but not the evals themselves.

## Using the results

Read the failed answers before changing anything. The fault can be in the tool's wording, in what the tool returns, in
the eval, or in the grader. Then change one thing and run it again. One run flipping is noise, not progress.

Some evals are marked `holdout`. They are skipped by default, and their failures are counted but not shown. Never tune
against them: they show whether a fix works beyond the evals we looked at.
