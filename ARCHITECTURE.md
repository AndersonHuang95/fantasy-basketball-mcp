# Architecture

An MCP server that reads an ESPN league, projects each team's week, and simulates it to estimate win probabilities.

## Where things live

| Question | File |
| --- | --- |
| What tools can the LLM call? | `server.py` |
| How is a weekly forecast put together? | `analysis.py` |
| Who should I add and drop? | `pickups.py`, ranked by `ranking.py` |
| Who should I start or sit, and does it matter? | `start_sit.py` |
| Is this week close, won or lost, and what should I do about it? | `strategy.py` |
| Which moves work best together? Who is worth stashing for next week? | `gameplan.py` |
| Which day should I make each move? | `week_plan.py`, searched by `schedule.py` |
| Why did a player's minutes change? | `roles.py` |
| How is a trade judged, or found? | `trade_tools.py` |
| When is an injured player back? Who has games left? | `outlook.py`, using ESPN's report from `injuries.py` |
| What changed since yesterday? | `brief.py`, which remembers days in `brief_store.py` |
| Is today's lineup right as set in ESPN? | `lineup_check.py` |
| What if a doubtful player sits? | `availability.py` |
| What is the latest news on a player? | `news.py` |
| What is the LLM told to do? | `instructions.py`, and the docstrings in `server.py` |
| Who is on waivers, and until when? | `waivers.py` |
| What is the score right now? | `scores.py` |
| How many adds are left? | `moves.py` |
| Who starts each day, and what do they produce? | `lineup.py`, `projection.py` |
| How likely is a player to sit out? | `attendance.py` |
| How does that become a win probability and a range? | `simulation.py` |
| Where does the confidence level come from? | `confidence.py` |
| What does a roster move do to the rest of the season? | `trade.py` |
| Which of 20,000 possible trades are worth simulating? | `trade_search.py` |
| How good is a player, and how many minutes will they get? | `valuation.py` |
| What does ESPN's data look like? | `espn_types.py` |
| How is it fetched and cached? | `espn.py` |
| Which day or matchup is it? | `season.py` |
| Setup, login and settings | `cli.py`, `config.py` |
| Tunable numbers | `constants.py` |
| Are the forecasts any good? | `backtest/` at the project root; not shipped |
| How does a new version get published? | `RELEASING.md` |

`lineup`, `season`, `attendance`, `projection`, `simulation`, `confidence`, `trade`, `trade_search`, `ranking` and `strategy` know
nothing about ESPN or MCP, so they are the easiest to test and change.

## Path of a trade request

```text
server.evaluate_trade
  → espn.LeagueCache.get            fetch the league, or reuse it for 60 seconds
  → trade_tools.analyze_trade       names → players, free agents
      → outlook.OutlookBuilder      stats, injuries and games left for each player
      → trade.fit_roster            who is dropped, added or stashed on injured reserve
      → trade.SeasonModel           one per time frame: regular season, playoffs
          → projection.project_team     best lineup each day
          → simulation.sample_weeks     simulated matchups
          → simulation.matchup_odds     share won
```

The other decision tools are variations:

- `project_matchup` compares two teams directly and starts from the live score.
- `suggest_pickups` does that once per add/drop. It shortlists about 15 players, pairs each with the 3 weakest on the
  roster, and uses `SeasonModel` for the cost of keeping the swap.
- `plan_week` spreads the adds left over the week. A roster spot is a list of players and the day each one arrives, and
  only games in between count. `schedule.py` adds the best move, then the best one given that, screening every option with
  400 simulations and the last 8 with 2,000. The backtest runs the same code.
- `find_trades` scores every 1-for-1 and 2-for-2 deal with the quick estimate in `trade_search.py`, then gives the best
  14 the full simulation.

## Glossary

| Term | Meaning |
| --- | --- |
| Scoring period | One **day**, counted from opening night. ESPN's name. |
| Matchup period | One head-to-head matchup, usually Monday to Sunday. Also ESPN's name. |
| Window | Which stats to average, such as `last_15`. Not a date range in the schedule. |
| Blend | The default window: season average, ESPN's projection and the last 30 days, mixed, then scaled to expected minutes. |
| Expected minutes | Minutes a player should get next, from the season and the last 30, 15 and 7 days. |
| Luck | Randomness that evens out over time, such as hot nights and missed games. |
| Misjudged | Error in a player's average. It is the same every day, so more games do not cancel it. |
| Outlook | One player's projection inputs: stats, availability, games left. |
| Value | A player's z-scores added up. Decides who starts and who gets dropped. |
| Components | The box-score parts we simulate (2PM, 3PM, misses...). Points are derived from them. |
| Time frame | The rest of the regular season, or the playoffs. Judged by its typical matchup, which may last two weeks. |
| Punt | A category the user chose to concede. It counts as lost, and players are rated without it. |
| Banked | Stats already scored in the current matchup. |

## Easy to get wrong

- `print()` breaks the server, because stdout carries the MCP protocol. Use `log`.
- Before/after comparisons need the same seed, or you measure luck.
- Weekly forecasts start today; trades start tomorrow.
- Players on injured reserve are left out of weekly forecasts. In season models they take an active spot on the day they
  are due back, and the weakest player is dropped that day.
- A team's before and after must go through the same `fit_roster`, or the difference includes roster clean-up.
- Picking the best of many options also picks the luckiest. Shrink the gain (`PICKUP_GAIN_KEPT`) before showing it.
- ESPN can list a recent window with one game and zero minutes. Treat it as no data, not as a lost role.
- Never assume another team is punting. `punt` applies to the user's team only, once they confirm it.
- ESPN has two scores. `cumulativeScore` gains a day's games overnight; `cumulativeScoreLive` moves during games.
  espn-api's `scoreboard` reads the first, so use `scores.fetch_score`. A game leaves the projection at tip-off, so a
  late score loses it entirely.
- ESPN's weekly add limit can be a daily allowance: 0.571 a day means 4 in a full week. Only days with NBA games count,
  and the result is rounded to the nearest whole number, so a week with one or two days off allows 3. Checked against nine
  weeks of a real league. Use `LeagueData.move_summary`, never a fixed number.
- A gap between two options needs a size, not just a direction. Return a verdict such as `coin_flip` with it, or the LLM
  builds a confident case from stats that make no difference.
- A week is only punted in the regular season, and only in leagues that count one win per matchup.
- espn-api's `free_agents` includes players on waivers without saying so. Check `LeagueData.waivers`.
- If a tool guesses (say, an injury return date), include the guess in the result. The LLM can then check it and call
  again with a correction.
- Passing tests do not mean better predictions. The settings in `constants.py` were measured on past seasons and the
  result was scored on past matchups. Score any change with `backtest/replay.py --against`, `pickups.py` or `trades.py`.

- The win-probability range covers how good the players are, not who plays. `availability` covers that.
- `morning_brief` is the only tool that writes anything: one file on the user's computer. So it is the only one not marked
  read-only, and hosts may ask before running it. Evals and tests must never use the real one.
- The headline win chance assumes the best lineup every day, not the one set in ESPN. Never add a lineup gain to it.
- News never changes a number. It is attached for the LLM to weigh, so a tool that recommends players should pass its
  result through `news.attach_news`.
- Claude Code cuts a server's instructions, and each tool's description, at 4,096 characters. Keep `instructions.py`
  for rules that span tools; put advice about one tool in its docstring. A test checks both.
- espn-api's `player_info` leaves out the last 7, 15 and 30 days. Use `news.fetch_player`.

## Tested and left out

Measured on three past seasons. Worth knowing before trying again.

| Idea | Result |
| --- | --- |
| Real remaining opponents instead of an average one | Moves a season by about 0.2 wins |
| Bench players filling in for sitting starters | Forecast error 0.2216, against 0.2199 without |
| Pulling early-week forecasts toward 50% | Learned on two seasons, did not hold on the third. More doubt per day left works instead (`PICKUP_SPREAD_PER_DAY`) |
| Adjusting for the NBA opponent | No better weekly forecasts or pickups |
| Counting teammate injuries in the numbers | Helps if you know who sits tonight, but past reports are not available to test |

## Adding a tool

Copy the shape of `project_matchup`; it touches every step.

1. **Logic** in `analysis.py`, or its own file if it is a new topic: a plain function, league data in, dict out.
2. **Wrapper** in `server.py`: an `@_tool` function that calls it. Its docstring is how the LLM decides when to use it.
3. **Tests** using the fake league in `tests/conftest.py`: check direction ("a better player raises win probability"),
   not exact numbers. The fake league is our guess at ESPN's data, so try a real league too.
4. **Finish**: add it to the README table, then restart the MCP host.
