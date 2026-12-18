# Architecture

An MCP server that reads an ESPN league, projects each team's week, and simulates it to estimate win probabilities.

## Where things live

| Question | File |
| --- | --- |
| What tools can the LLM call? | `server.py` |
| How is a tool's answer put together? | `analysis.py` |
| When is an injured player back? Who has games left? | `outlook.py`, using ESPN's report from `injuries.py` |
| Who is on waivers, and until when? | `waivers.py` |
| Who starts each day, and what do they produce? | `lineup.py`, `projection.py` |
| How likely is a player to sit out? | `attendance.py` |
| How does that become a win probability and a range? | `simulation.py` |
| Where does the confidence level come from? | `confidence.py` |
| What does a trade do to each roster? | `trade.py` |
| How good is a player (z-scores)? | `valuation.py` |
| What does ESPN's data look like? | `espn_types.py` |
| How is it fetched and cached? | `espn.py` |
| Which day or matchup is it? | `season.py` |
| Setup, login and settings | `cli.py`, `config.py` |
| Tunable numbers | `constants.py` |
| Are the forecasts any good? | `backtest/` at the project root; not shipped |

`lineup`, `season`, `attendance`, `projection`, `simulation`, `confidence` and `trade` know nothing about ESPN or MCP,
so they are the easiest to test and change.

## Path of a trade request

```text
server.evaluate_trade
  → espn.LeagueCache.get            fetch the league, or reuse it for 60 seconds
  → analysis.analyze_trade          names → players, free agents
      → outlook.OutlookBuilder      stats, injuries and games left for each player
      → trade.evaluate_two_sided    before and after, for both teams
          → projection.project_team     best lineup each day
          → simulation.sample_weeks     simulated weeks
          → simulation.matchup_odds     share of weeks won
```

`project_matchup` follows the same path, but compares two teams directly and starts from the live score.

## Glossary

| Term | Meaning |
| --- | --- |
| Scoring period | One **day**, counted from opening night. ESPN's name. |
| Matchup period | One head-to-head matchup, usually Monday to Sunday. Also ESPN's name. |
| Window | Which stats to average, such as `last_15`. Not a date range in the schedule. |
| Blend | The default window: season average, ESPN's projection and the last 30 days, mixed. |
| Luck | Randomness that evens out over time, such as hot nights and missed games. |
| Misjudged | Error in a player's average. It is the same every day, so more games do not cancel it. |
| Outlook | One player's projection inputs: stats, availability, games left. |
| Value | A player's z-scores added up. Decides who starts and who gets dropped. |
| Components | The box-score parts we simulate (2PM, 3PM, misses...). Points are derived from them. |
| Banked | Stats already scored in the current matchup. |

## Easy to get wrong

- `print()` breaks the server, because stdout carries the MCP protocol. Use `log`.
- Before/after comparisons need the same seed, or you measure luck.
- Weekly forecasts start today; trades start tomorrow.
- Players on injured reserve are left out of weekly forecasts but count in trades once they are due back.
- espn-api's `free_agents` includes players on waivers without saying so. Check `LeagueData.waivers`.
- If a tool guesses (say, an injury return date), include the guess in the result. The LLM can then check it and call
  again with a correction.
- Passing tests do not mean better predictions. The settings in `constants.py` were measured on past seasons and the
  result was scored on past matchups. Score any change with `backtest/replay.py --against`.

## Adding a tool

Copy the shape of `project_matchup`; it touches every step.

1. **Logic** in `analysis.py`: a plain function, league data in, dict out.
2. **Wrapper** in `server.py`: an `@_tool` function that calls it. Its docstring is how the LLM decides when to use it.
3. **Tests** using the fake league in `tests/conftest.py`: check direction ("a better player raises win probability"),
   not exact numbers. The fake league is our guess at ESPN's data, so try a real league too.
4. **Finish**: add it to the README table, then restart the MCP host.
