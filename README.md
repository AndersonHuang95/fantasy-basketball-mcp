# Fantasy Basketball MCP

**Know your odds. Make the moves that matter. Skip the ones that don't.**

Turn Claude into a co-manager for your ESPN fantasy basketball league. It plays out your real matchup thousands of times,
tells you what each move does to your chance of winning, and says so when the best move is no move. We
[tested it on eight past seasons](#how-accurate-is-it) and publish the results, including the weak ones.

Free, open source and read-only: it never changes your team.

<!-- mcp-name: io.github.AndersonHuang95/fantasy-basketball-mcp -->

## Three things to ask it

### 1. "Plan out my pickups for this week."

> Follow this schedule. It raises your win chance from **51% to 58%**.
>
> | When | Add | Drop | If he's taken |
> | --- | --- | --- | --- |
> | Mon, Dec 29 | Moussa Diabate | Spencer Jones | Jalen Smith |
> | Mon, Dec 29 | Bobby Portis | Kris Murray | |
> | Tue, Dec 30 | Jordan Walsh | Dru Smith | |
> | Fri, Jan 2 | Al Horford | Jordan Walsh | Jake LaRavia |
>
> It helps most in rebounds (47% to 82%), points (32% to 48%) and blocks (44% to 59%), and costs you a little in steals,
> FT% and turnovers. Only the first two moves are for today; check with me before the others.

**Why it matters:** in 1,550 close weeks from one league's past seasons, schedules like this raised the win rate by about 8
points. Making every move on the first day raised it by about 4.

### 2. "Anything I should know today?"

> **Nothing to do today.** You have an 86% chance to win this week (range 79% to 94%). None of your players has a game left
> today, and no pickup would help enough to matter.

**Why it matters:** it checks both rosters, your lineup and the wire, so you don't have to. From the second day on, it also
says what changed overnight: who got hurt, who is back, and how far your chance moved.

### 3. "How's my matchup looking this week?"

> You have a **79% chance to win** (range 68% to 88%, medium confidence), but watch Nikola Jokic, who is on your opponent's
> injured reserve. He has missed 15 straight games. If he is back for all four this week, you drop to **63%**.

**Why it matters:** one injury can matter more than everything else. You see how much rides on it, not just one
confident number. Jokic did come back, that Friday.

These are real numbers from one ESPN league, put into short answers. The first and third replay finished weeks of the
2025-26 season, using only what was known on the Monday morning. The second is from December 25, 2026.

It can also settle start/sit calls, compare trades for both sides and find players to stash for later weeks.

## Why this one

- **Every move is measured in win chance,** not player rankings, using your league's categories, lineup slots and add limit.
- **It is tested, and doesn't oversell.** If the simulation says a pickup adds 10 points to your win chance, it tells you 4,
  because past pickups delivered only about 40% of what was simulated.
- **It will tell you to do nothing.** Small gains are called small, and close calls are called coin flips.
- **Your login stays yours.** It runs on your computer, ESPN cookies go only to ESPN, and Claude never sees them.

**It may not be for you** if you want moves made for you overnight, or play on Yahoo. Forecasts, pickups and trades need a
head-to-head category league; points leagues get the lookup tools only. This is a beta, and trade advice is experimental.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and Claude Desktop, or any other
[Model Context Protocol](https://modelcontextprotocol.io) host that runs local servers.

```bash
uvx fantasy-basketball-mcp setup
```

Paste your league URL. Setup checks it with ESPN, finds your team, and can add the server to Claude Desktop for you.
Public leagues need nothing else. For a private league it asks for two ESPN cookies and keeps them in your system
keychain, not in a config file.

## Tools

| Tool | What it answers |
| --- | --- |
| `project_matchup` | Win probability for this week or a future one, overall and per category, with a range and a confidence level. Starts from the live score, says whether the week is close or lopsided, and shows your chance if each doubtful player plays or sits. |
| `suggest_pickups` | The best add/drop right now: a realistic gain in this week's win chance, who to drop, what that costs over the season, whether the player's role is growing, and how many adds you have left this week. Close weeks get one plan for all your adds; lopsided ones get a call to go all in, or to look ahead and stash players for next week. |
| `plan_week` | A schedule of pickups for the week: who to add on which day, who to drop, when each move can be made, and a backup if someone is taken. Also shows a version that reuses one roster spot, and what losing the dropped players would cost later. |
| `morning_brief` | What changed since yesterday, and what to do today: how your win chance moved, who is newly hurt or back on both teams, anyone with a game on your bench, and a pickup if one is worth it. Often that is "nothing to do". |
| `compare_starters` | Who to start when there is one spot, and whether it matters: the win chance with each player, and a verdict from coin flip to clear. |
| `evaluate_sitting` | Whether to bench someone and leave the spot empty, such as to protect a lead in turnovers. |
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

**Who plays** can matter more than anything else, and the range in step 4 does not cover it. So for up to three injured
or doubtful players on either team, `project_matchup` replays the matchup twice: once if he plays, once if he misses the
rest of it. That includes players on injured reserve who are due back, whom the main forecast leaves out. If one of them
could move your chance by 10 points or more, confidence drops a level. That cutoff is a judgment call.

**News** from ESPN comes with pickups, trades, start/sit choices and doubtful players, up to 14 days old. It never
changes the numbers; it is there for the LLM to read and weigh.

**The morning brief** remembers your win chance and both rosters' health, and compares them with the last brief from an
earlier day. It also checks the lineup you set in ESPN. Filling an open spot is always suggested unless it hurts; swapping
two players who both play is suggested only when it is worth at least 1 point. The server cannot message you by itself:
ask for the brief, or have your LLM app run "give me my morning brief" on a schedule. Your computer has to be awake then.

**Pickups** try each promising free agent against your three weakest players and re-run this week's matchup. The gain
shown is 40% of the simulated one, because that is about how much past pickups delivered.

**Strategy** depends on the win chance. Between 15% and 85%, the adds you have left are planned together, each chosen
with the earlier ones already made. Above 85%, it looks for players who help next week without costing more than 2
points this week. Below 15%, it goes all in only if your adds can realistically lift you out of that range; otherwise it
calls a punt week and looks ahead. It never punts in the playoffs, or in leagues where every category counts in the
standings. These cutoffs are judgment calls, and the stashes have not been tested on past seasons.

**Trades** run the same model on every roster in the league, before and after the deal. A team over the roster limit
drops its least valuable player, and an open spot goes to the best healthy free agent who is not on waivers. An injured
arrival uses the injured-reserve spot if it is free, and someone is dropped when an injured player returns. You can
concede categories with `punt`. Both versions of a team share the same random draws, so the difference mostly reflects
the move rather than simulation noise.

Return dates come from ESPN's public injury report, which tends to be optimistic. They are returned with every result
as assumptions; if the LLM finds better news, it can call again with `return_dates`.

### How accurate is it?

Replayed on 816 past matchups from one 16-team league (2018-19 to 2025-26), each forecast twice: at the start of the week
and with three days left. Error is the average squared miss: 0 is perfect, and always saying 50% scores 0.25.

| Error (lower is better) | This app | Spreadsheet | Perfect foresight |
| --- | --- | --- | --- |
| Start of the week | 0.220 | 0.231 | 0.176 |
| Three days left | 0.149 | 0.170 | 0.138 |

- **Spreadsheet:** the score so far, plus each player's season average times games left.
- **Perfect foresight:** the same model, told in advance who will play, how good each player really is that season, and
  every roster move. The error left over is mostly game-to-game luck, so 0 is out of reach.
- **The lead is clear** late in the week (0.021 ±0.009) and smaller at the start (0.011 ±0.007).
- **Five of the eight seasons are a tougher test,** because the model's settings were measured on the other three. There
  the errors were 0.223 and 0.155. The start-of-week lead over the spreadsheet (0.008 ±0.009) could be luck.

| Favorite's win probability | Forecasts | Average forecast | Actually won |
| --- | --- | --- | --- |
| 50-60% | 456 | 55% | 53% |
| 60-70% | 393 | 65% | 63% |
| 70-80% | 309 | 75% | 75% |
| 80-90% | 210 | 85% | 81% |
| 90%+ | 264 | 97% | 93% |

The confidence level tracks accuracy too.

| Confidence (before any guesses) | Forecasts | Error |
| --- | --- | --- |
| High: range up to 10 points wide | 260 | 0.06 |
| Medium: up to 20 points | 508 | 0.17 |
| Low: wider | 864 | 0.23 |

Strong favorites still win a little less often than forecast. One setting, how much can change by the end of the week, was
chosen using all eight seasons. Past injury reports were not available, so recent missed games stood in for them.

**Pickups.** Making the suggested add/drop in past matchups changed the chance of winning by +1.6 points (±2.4) from the
start of the week and +2.5 (±2.3) with three days left. Adding the hottest player instead changed it by +0.3 and -1.2.
± is the 95% margin, so only the late-week gain is clearly more than luck. These tests assume every claim
succeeds, and leave out players who ended the season little owned, which may flatter them a little.

**Several pickups together.** In 2,435 close weeks from 2019 to 2026, making the whole plan changed the win rate by +3.7
points (±2.0) from the start of the week and +5.6 (±2.7) with three days left, against +1.6 and +2.5 for its first move
alone. As many adds spent on the hottest players changed it by -1.5 and -4.7.

| Plans by size | Weeks | Change in win rate |
| --- | --- | --- |
| One move is big enough to matter | 1,220 | +6.2 (±2.3) |
| Only the moves together are | 777 | +4.2 (±2.8) |
| Not even together | 438 | -0.3 (±2.9) |

So a plan of small moves is recommended when its total passes the bar. Be careful with the middle row: those plans gained 9
to 10 points a season in 2019 to 2022, but between -5 and +1.5 since, and totals just over the bar gained +2.6 (±5.8).

**Pickups spread over the week.** In 1,550 close weeks, planning from the first day with up to four adds, the schedule from
`plan_week` changed the win rate by +8.2 points (±2.0), against +3.6 (±2.0) for making every move on day one. Reusing one
roster spot gained +4.5 (±1.6). About one planned player a week was taken by another team first, and the rest of the week was
planned again. This scores only the week itself, so the tool warns when the players dropped would cost a typical later
week more than the schedule gains, and then prefers the one-spot version if that is worth making. That preference has not
been backtested.

**Do pickups matter at all?** In the same league, the pickups managers really made over five seasons raised their
win rate from 40% to 50% in the weeks they made them, mostly through extra starts rather than clever picks. See
[the study](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/backtest/README.md#do-pickups-really-matter).

**Trades.** On random past deals, the predicted direction was right 82% of the time for changes of 6 points or more, but
only 57% below 3. Deals suggested by `find_trades` gained less than 1 point per side on average, within the margin of
luck, and both teams gained in 12% of them. Use them as conversation starters.

To check this on your own league, see [backtest/](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/backtest/README.md).

### Limitations

- `plan_week` was tested only from the first day of close weeks. It leaves out players on waivers, does not remember its
  last plan, and cannot tell you when a player in it is taken; ask again.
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
- `morning_brief` saves a small file, `briefs.json`, next to your settings on your computer. It holds two days of win chances,
  rosters and injury statuses, and no login. `logout` deletes it.
- Cookies are sent only to ESPN. They are never tool arguments or results, so the LLM never sees them.
- Team names are shared with your LLM host; other managers' real names are not.

## Development

```bash
uv sync
uv run pytest
uv run ruff check src tests backtest evals scripts
uv run mypy
uv run fantasy-basketball-mcp setup   # run from this checkout
```

To check how well Claude uses the tools, see [evals/](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/evals/README.md).

New to the code? Start with [ARCHITECTURE.md](https://github.com/AndersonHuang95/fantasy-basketball-mcp/blob/main/ARCHITECTURE.md).

ESPN's API is unofficial and can change without notice. Built on [`espn-api`](https://github.com/cwendt94/espn-api).

## Version log

Newest first. Forecast error is the average squared miss on past matchups; lower is better, and always saying 50%
scores 0.25.

### 0.5.0 (beta)

Forecasts are unchanged. This release turns them into a routine: a brief each day, a plan for each week, and a clear view of
who could swing it.

- **Plan your week:** the new `plan_week` gives a schedule of pickups by day, with a deadline for each and a backup where
  there is one. On past weeks, spreading adds out beat making them all on day one. See
  [How accurate is it?](#how-accurate-is-it).
- **Start your day:** the new `morning_brief` says what changed since yesterday and what to do today. It also spots a player
  with a game on your bench. To compare days, it saves a small file on your computer.
- **See who decides it:** `project_matchup` shows your win chance if each doubtful player plays and if he sits, for both
  teams, and is less confident when one of them could swing the week. The headline names anyone who could.
- **News with advice:** suggested pickups, drops, trades and starters come with ESPN's latest report on each player, and say
  who was checked and had none.
- **Pickups:** `suggest_pickups` takes players to `avoid`, such as one who just lost his role, and plans again without them.
  Plans of several small moves are now backed by a test on past seasons.
- **Fixed:** `get_player` left out the last 7, 15 and 30 days.
- **Fixed:** the server's instructions were longer than Claude Code allows, so it dropped the last ones, including to
  always give the range and confidence level.
- **Testing:** 16 new [evals](evals/README.md) check Claude's answers on who plays, the news, the brief and weekly plans.

### 0.4.0 (beta)

Forecasts are unchanged. This release fixes the weekly add limit and makes advice match the numbers behind it.

- **Weekly add limit, fixed:** ESPN counts only days with NBA games, so a league that usually allows 4 adds allows 3 in
  a week with a day off, such as Christmas week. We showed 4. `get_league_overview` now lists the limit for every week
  left.
- **Start or sit:** two new tools measure lineup choices instead of guessing from averages.
  - `compare_starters` gives your win chance with each player in the spot, and says whether it is a coin flip, a lean or
    a clear choice.
  - `evaluate_sitting` shows what benching someone and leaving the spot empty does, such as to protect turnovers.
- **Close and lopsided weeks:** `project_matchup` and `suggest_pickups` now recommend what to do with the week: push,
  protect a lead, go all in, or punt it. Close weeks get one plan for all your adds. Lopsided weeks get players to stash
  for next week. The plans and stashes have not been tested on past seasons.
- **Honest confidence:** answers are only as firm as the measured gap, and equally good pickups are listed as
  `interchangeable`.
- **Testing:** nine new [evals](evals/README.md). Some ask a follow-up, such as "how much does that change my chance?",
  and fail a confident first answer that does not hold up.

### 0.3.0 (beta)

| At the start of the week | Before | Now |
| --- | --- | --- |
| Average chance given to favorites, who won 62% | 67% | 64% |
| Forecast error, eight seasons | 0.2219 | 0.2205 |

- **Forecasts:** early-week win chances are less overconfident, because more can go wrong with more days left. The drop in
  error is small enough to be luck. Forecasts with three days left are unchanged.
- **Plain-English results:** trades and pickups now say which categories get better and worse, each one's chance
  of winning before and after (assists 42% → 55%), the overall chance, and a rating out of 10. 5 means no real change.
- **Pickups:**
  - `suggest_pickups` can plan for next week (`matchup_period`), with that week's games, add limit and start date.
    On the last day of a week it points there.
  - Each pickup lists the dates he plays, so back-to-backs stand out when you have adds to spare.
  - On the last day of a week, the timing note says whether an add counts toward this week or next. Once that day's
    games start, ESPN counts it toward next week.
- **Testing:**
  - Accuracy is now measured on eight seasons instead of three, and against a spreadsheet.
  - Real pickups from past seasons are now replayed, to measure how much they helped teams win.
  - New [evals](evals/README.md) check how well Claude uses the tools, on 18 questions from real use.
- **Releases:** one script bumps the version and tags it, and each release is also published to the MCP registry.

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
