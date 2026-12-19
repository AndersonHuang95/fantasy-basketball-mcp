# Fantasy Basketball MCP

A **read-only** [Model Context Protocol](https://modelcontextprotocol.io) server for ESPN fantasy basketball. It lets
Claude, or any MCP host that runs local servers, answer *"will I win this week?"* and *"should I take this trade?"*
from your real league instead of pasted screenshots.

**Beta.** Works with head-to-head category leagues; points leagues get the lookup tools only. Trade evaluation is
experimental.

<!-- mcp-name: io.github.AndersonHuang95/fantasy-basketball-mcp -->

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```bash
uvx fantasy-basketball-mcp setup
```

Paste your league URL. Setup checks it with ESPN, finds your team, and can add the server to Claude Desktop for you.
Public leagues need nothing else. For a private league it asks for two ESPN cookies and keeps them in your system
keychain, not in a config file.

## Tools

| Tool | What it answers |
| --- | --- |
| `project_matchup` | Win probability for this week or a future one, overall and per category, with a range and a confidence level. Starts from the live score. |
| `suggest_pickups` | The best add/drop right now: a realistic gain in this week's win chance, who to drop, what that costs over the season, whether the player's role is growing, and how many adds you have left. |
| `evaluate_trade` | **Experimental.** How a trade changes **both** teams' chances, in the regular season and the playoffs, and what it does to each team's strengths. |
| `find_trades` | **Experimental.** Trades expected to help both teams, with facts for an honest pitch. |
| `get_team_roster` | Player stats, z-scores and injuries, plus projected category strengths ranked against the league. |
| `get_free_agents` | Browse available players, ranked by recent production. Players on waivers are listed apart, with the date they clear and the games left after it. |
| `get_matchup` | Live or final category score, including games in progress. |
| `get_player` | One player across season, last 7/15/30 days and projection, with news. |
| `get_league_overview`, `get_standings`, `get_recent_activity` | League settings, records and transactions. |

## How it works

Adding up player ratings is a poor way to judge a fantasy team: it credits injured players, players stuck on the
bench, and categories you already win easily. This server models the week instead.

1. **Set the lineup.** For each day, find the best set of players with games who can legally fill your league's slots.
   This is a maximum-weight matching; because each player's value is the same in any slot, a greedy algorithm with
   augmenting paths is exact (tested against brute force).
2. **Project the totals.** Add up what those starters produce, allowing for injuries, return dates and rest days.
   Games that have already tipped off come from the live score. By default, a player's average blends their season,
   ESPN's projection and their last 30 days, scaled to the minutes they should get next. Recent weeks count most
   there, so a new role shows up in days.
3. **Simulate.** Draw 4,000 versions of the week for each team. Shots are simulated rather than points, so PTS, 3PM
   and FG% stay consistent with each other. The share of weeks won is the win probability. The simulation allows for
   hot and cold nights, minutes, absences that come in streaks, averages that are simply wrong, and mid-week pickups.
4. **Say how sure it is.** Replay the week with each team's averages nudged by a typical error. The middle 80% of those
   answers is the range, and its width sets the confidence level. Confidence is about the number, not the team.

**Pickups** try each promising free agent against your three weakest players and re-run this week's matchup. The gain
shown is 40% of the simulated one, because that is about how much past pickups delivered.

**Trades** run the same model on every roster in the league, before and after the deal. A team over the roster limit
drops its least valuable player, and an open spot goes to the best healthy free agent who is not on waivers. An injured
arrival uses the injured-reserve spot if it is free, and someone is dropped when an injured player returns. You can
concede categories with `punt`. Both versions of a team share the same random draws, so the difference mostly reflects
the move rather than simulation noise.

Return dates come from ESPN's public injury report, which tends to be optimistic. They are returned with every result
as assumptions; if the LLM finds better news, it can call again with `return_dates`.

### How accurate is it?

Replayed on 288 past matchups from one 16-team league (2023-24 to 2025-26), each forecast twice: at the start of the
week and with three days left.

| Favorite's win probability | Forecasts | Average forecast | Actually won |
| --- | --- | --- | --- |
| 50-60% | 143 | 55% | 50% |
| 60-70% | 135 | 65% | 70% |
| 70-80% | 120 | 75% | 75% |
| 80-90% | 89 | 85% | 79% |
| 90%+ | 89 | 96% | 97% |

The confidence level tracks accuracy too. Error is the average squared miss; always saying 50% scores 0.25.

| Confidence (before any guesses) | Forecasts | Error |
| --- | --- | --- |
| High: range up to 10 points wide | 83 | 0.03 |
| Medium: up to 20 points | 141 | 0.16 |
| Low: wider | 352 | 0.22 |

At the start of the week, favorites given an average of 67% won 62%, so early forecasts still run slightly high. The
model's settings were measured on the same seasons, so expect new seasons to do a little worse. Past injury reports
were not available, so recent missed games stood in for them.

**Pickups.** Making the suggested add/drop in past matchups changed the chance of winning by +1.5 points (±2.2) from the
start of the week and +2.5 (±2.3) with three days left. Adding the hottest player instead changed it by +0.3 and -1.2.
± is the 95% margin, so only the late-week gain is clearly more than luck. These tests assume every claim
succeeds, and leave out players who ended the season little owned, which may flatter them a little.

**Do pickups matter at all?** In the same league, the pickups managers really made over five seasons raised their
win rate from 40% to 50% in the weeks they made them, mostly through extra starts rather than clever picks. See
[the study](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/backtest/README.md#do-pickups-really-matter).

**Trades.** On random past deals, the predicted direction was right 82% of the time for changes of 6 points or more, but
only 57% below 3. Deals suggested by `find_trades` gained less than 1 point per side on average, within the margin of
luck, and both teams gained in 12% of them. Use them as conversation starters.

To check this on your own league, see [backtest/](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/backtest/README.md).

### Limitations

- Trades are judged against an average opponent, not your remaining schedule. Real opponents moved a season by only about
  0.2 wins in testing.
- `find_trades` covers 1-for-1 and 2-for-2 deals between healthy players.
- When a starter sits out, the model does not move a bench player into the open slot. Adding that did not improve
  forecasts.
- Teammate injuries are shown next to a pickup but do not change its numbers, because past injury reports are not
  available to test them.
- Assumes both managers set their best lineup daily. Pickups are a league-average allowance, not a prediction of who
  will be added.
- Ignores the NBA opponent. Players do better against bad teams, but including that improved neither weekly
  forecasts nor pickups.
- Models the nine standard categories. Others your league scores are listed as `unsupported_categories`.
- Matchup weeks are assumed to run Monday to Sunday.
- Points leagues can use the lookup tools, but not `get_team_roster`, `project_matchup`, or the pickup and trade tools.
- While a game is in progress, its stats so far count but the rest of it does not, so evening forecasts run a little low
  for teams that are still playing.

## Configuration

`setup` covers most people. Environment variables override it, for CI or machines without a keychain.

| Variable | Meaning |
| --- | --- |
| `ESPN_LEAGUE_ID` | Number after `leagueId=` in your league URL. |
| `ESPN_TEAM_ID` | Your default team. |
| `ESPN_S2`, `ESPN_SWID` | ESPN cookies for private leagues. Set both or neither. |
| `ESPN_SEASON` | Year the season **ends** (2026-27 is `2027`). Defaults from today's date. |
| `ESPN_CACHE_SECONDS` | How long league data is reused between calls (default `60`). The score is always fetched fresh. |

`fantasy-basketball-mcp doctor` checks your configuration, and `logout` deletes it. ESPN cookies expire from time to
time; run `setup` again if access is denied.

## Privacy

- No ESPN write endpoints are called. It cannot add, drop, trade or set lineups.
- Cookies are sent only to ESPN. They are never tool arguments or results, so the LLM never sees them.
- Team names are shared with your LLM host; other managers' real names are not.

## Development

```bash
uv sync
uv run pytest
uv run ruff check src tests backtest scripts
uv run mypy
uv run fantasy-basketball-mcp setup   # run from this checkout
```

New to the code? Start with [ARCHITECTURE.md](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/ARCHITECTURE.md).

ESPN's API is unofficial and can change without notice. Built on [`espn-api`](https://github.com/cwendt94/espn-api).

## Version log

Newest first. Forecast error is the average squared miss on past matchups; lower is better, and always saying 50%
scores 0.25.

### 0.2.0 (beta)

| Forecast error | Before | Now |
| --- | --- | --- |
| Start of the week | 0.2199 | 0.2156 |
| Three days left | 0.1415 | 0.1392 |

- **Forecasts:** averages are now scaled to the minutes a player should get next, so a new role shows up in days. This
  is the change measured above.
- **Pickups:** added `suggest_pickups`. Players on waivers are listed apart from free agents, with the date they clear.
- **Trades:** added `find_trades`. `evaluate_trade` now covers the regular season and playoffs separately, injured
  reserve, strong and weak categories, and punting.
- **Live scores:** scores now include today's games. They used to stop at the end of the previous day, so forecasts lost
  every game from tip-off until ESPN's overnight update.
- **Move limits:** pickups show how many adds you have used and have left, and say so when there are none.
- **Data age:** every result has an `as_of` time.
- **First public code:** matchup win probability with a range and confidence level, two-sided trades, league lookups,
  and guided setup.

## License

MIT
