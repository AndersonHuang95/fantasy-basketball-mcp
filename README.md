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
| `evaluate_trade` | **Experimental.** How a trade changes **both** teams' weekly win probability for the rest of the season. |
| `get_team_roster` | Player stats, z-scores and injuries, plus projected category strengths ranked against the league. |
| `get_free_agents` | Who to add, ranked by recent production. Players on waivers are listed apart, with the date they clear and the games left after it. |
| `get_matchup` | Live or final category score. |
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
   ESPN's projection and their last 30 days.
3. **Simulate.** Draw 4,000 versions of the week for each team. Shots are simulated rather than points, so PTS, 3PM
   and FG% stay consistent with each other. The share of weeks won is the win probability. The simulation allows for
   hot and cold nights, minutes, absences that come in streaks, averages that are simply wrong, and mid-week pickups.
4. **Say how sure it is.** Replay the week with each team's averages nudged by a typical error. The middle 80% of those
   answers is the range, and its width sets the confidence level. Confidence is about the number, not the team.

**Trades** run the same model on every roster in the league, before and after the deal. A team that ends up over the
roster limit drops its least valuable player, and an open spot is filled by the best healthy free agent who is not on waivers. Both versions
of a team share the same random draws, so the difference mostly reflects the trade rather than simulation noise.

Return dates come from ESPN's public injury report, which tends to be optimistic. They are returned with every result
as assumptions; if the LLM finds better news, it can call again with `return_dates`.

### How accurate is it?

Replayed on 288 past matchups from one 16-team league (2023-24 to 2025-26), each forecast twice: at the start of the
week and with three days left.

| Favorite's win probability | Forecasts | Average forecast | Actually won |
| --- | --- | --- | --- |
| 50-60% | 150 | 55% | 52% |
| 60-70% | 123 | 64% | 67% |
| 70-80% | 128 | 75% | 72% |
| 80-90% | 84 | 85% | 82% |
| 90%+ | 91 | 95% | 97% |

The confidence level tracks accuracy too. Error is the average squared miss; always saying 50% scores 0.25.

| Confidence (before any guesses) | Forecasts | Error |
| --- | --- | --- |
| High: range up to 10 points wide | 82 | 0.05 |
| Medium: up to 20 points | 142 | 0.15 |
| Low: wider | 352 | 0.22 |

At the start of the week, favorites given an average of 67% won 62%, so early forecasts still run slightly high. The
model's settings were measured on the same seasons, so expect new seasons to do a little worse. Past injury reports
were not available, so recent missed games stood in for them.

To check this on your own league, see [backtest/](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/backtest/README.md).

### Limitations

- Trade results have **not** been checked against past trades. Treat them as estimates. They use an average opponent in
  an average week, so your remaining schedule, the playoffs and any categories you punt are not considered yet.
- Bench depth is undervalued, mostly in trades: when a starter sits out, the model does not move a bench player into
  the open slot.
- Assumes both managers set their best lineup daily. Pickups are a league-average allowance, not a prediction of who
  will be added.
- Ignores the NBA opponent. Players do better against bad teams, but including that did not improve weekly forecasts.
- Models the nine standard categories. Others your league scores are listed as `unsupported_categories`.
- Matchup weeks are assumed to run Monday to Sunday.
- Points leagues can use the lookup tools, but not `get_team_roster`, `project_matchup` or `evaluate_trade`.

## Configuration

`setup` covers most people. Environment variables override it, for CI or machines without a keychain.

| Variable | Meaning |
| --- | --- |
| `ESPN_LEAGUE_ID` | Number after `leagueId=` in your league URL. |
| `ESPN_TEAM_ID` | Your default team. |
| `ESPN_S2`, `ESPN_SWID` | ESPN cookies for private leagues. Set both or neither. |
| `ESPN_SEASON` | Year the season **ends** (2026-27 is `2027`). Defaults from today's date. |
| `ESPN_CACHE_SECONDS` | How long league data is reused between calls (default `60`). |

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
uv run ruff check src tests backtest
uv run mypy
uv run fantasy-basketball-mcp setup   # run from this checkout
```

New to the code? Start with [ARCHITECTURE.md](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/ARCHITECTURE.md).

ESPN's API is unofficial and can change without notice. Built on [`espn-api`](https://github.com/cwendt94/espn-api).

## License

MIT
