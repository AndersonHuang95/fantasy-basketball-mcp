# Backtest

Checks whether the forecasts are any good, by replaying past matchups. The server does not use this folder, and it is
not part of the PyPI package.

## Run it

Run `fantasy-basketball-mcp setup` first. Then, from the project root:

```bash
uv run python backtest/download.py 2019 2020 2021 2022 2023 2024 2025 2026
uv run python backtest/measure.py --seasons 2024 2025 2026
uv run python backtest/replay.py
uv run python backtest/pickups.py
uv run python backtest/plans.py --save plans
uv run python backtest/streaming.py --save streaming
uv run python backtest/trades.py
uv run python backtest/real_pickups.py --seasons 2022 2023 2024 2025 2026
```

Every script uses all downloaded seasons unless you pass `--seasons`. The single-pickup and trade results in the main README
use 2024 to 2026; whole plans and `streaming.py` use all eight.

| Script | What it does |
| --- | --- |
| `download.py` | Saves NBA game logs and your league's lineups and results. Seasons are named by the year they end. |
| `measure.py` | Measures the settings in `constants.py`, next to the values the app uses. |
| `replay.py` | Forecasts each past matchup with the app's real code, then compares with who won and with a spreadsheet. |
| `pickups.py` | Makes the suggested add/drop in each past matchup and checks if it helped. |
| `plans.py` | Makes the whole suggested plan, up to four pickups, and scores it after each move. Takes about eight minutes; `--load plans` shows saved results again. |
| `streaming.py` | Compares making every move on day one with spreading the same adds over the week. Takes about 17 minutes; `--load streaming` shows saved results again. |
| `trades.py` | Tries deals that were never made, then scores them with what the players really did. |
| `real_pickups.py` | Takes away the pickups teams really made, then adds them back one at a time. |

`history.py` is shared: it answers "what was known on this day?" so a forecast never sees later games.

## Did my change help?

```bash
uv run python backtest/replay.py --save before
```

Make your change in `src/`, then:

```bash
uv run python backtest/replay.py --against before
```

It answers "better", "worse" or "too close to call". Most ideas turn out too close to call.

## Do pickups really matter?

Yes. `real_pickups.py` replayed 1,168 team-weeks from one 16-team league, 2021-22 to 2025-26. Teams that made pickups won
50% of those weeks, and would have won 40% without them.

| Pickups restored | Change in win rate |
| --- | --- |
| First | +3.5 points (±1.8) |
| Second | +2.3 (±1.5) |
| Third | +4.0 (±1.5) |
| Fourth, the league's weekly limit | +4.3 (±1.9) |
| All of them | +10.6 (±1.8) |

- **They rarely backfire.** The week's result improved 14% of the time and got worse 3% of the time.
- **Activity matters more than picking.** Adding the top-rated available player on the same days gained +8.3, so
  managers' own choices were worth only +2.3 (±1.7). Pickups gave about 2.3 extra starts a week.
- **No sign of lasting skill.** A team's gains in odd weeks barely predicted its gains in even weeks (correlation 0.10).
- **Long-term value is a coin flip.** The dropped player was better for the rest of the season 48% of the time.

Read it with care: each week is judged alone, so earlier pickups are already on the roster. Managers choose when to move,
so the split between first and fourth is less certain than the total. The replay sets the best lineup every day, for
both teams.

## Is it better to spread pickups over the week?

Yes, if any roster spot can be used. `streaming.py` replayed 1,550 close team-weeks from the first day, with up to four
adds each. When another team had really taken a player by the planned day, the rest of the week was planned again.

| Way to use the adds | Change in win rate | Beyond the app's plan | Roster players dropped |
| --- | --- | --- | --- |
| The app's plan, all on day one | +3.6 points (±2.0) | | 2.7 |
| One spot reused all week | +4.5 (±1.6) | +0.8 (±1.8) | 1.0 |
| Any day, any spot | +8.2 (±2.0) | +4.6 (±1.6) | 3.3 |

- **Timing is what helps.** The same search limited to day one did no better than the app's plan (-0.8 ±0.7).
- **It is not just more moves.** It made 3.7 a week against 2.7, but still gained +5.3 (±2.8) in weeks with no more moves.
- **It held in all eight seasons,** from +2.9 to +9.0, though most single seasons are too small to prove it alone.
- **Plans break.** About one planned pickup a week was taken first. Without planning again, the gain beyond the app's plan
  fell to +2.3 (±1.6).
- **One reused spot** won about as often as the app's plan while giving up far fewer players.

The cost of the dropped players after the week is not counted, and later injury news is ignored. `plan_week` runs the same
search, from `schedule.py`.

## Good to know

- Needs a head-to-head category league. Only the regular season, from matchup 4 on, is replayed.
- `backtest/data/` is gitignored because it holds your league's lineups and results. Team and owner names are not saved.
- Past injury reports are not available, so a run of missed games stands in for them.
- Only the 450 most-owned players are downloaded, judged at the end of the season. Players who faded are missing, so
  `pickups.py` and `plans.py` may flatter the results a little.
- Each matchup is forecast twice (full week, and 3 days left), so the two results are related, not independent.
- The settings were measured on 2024 to 2026, so `replay.py` also reports the other seasons separately. Keep measuring on
  those three only, or the others stop being a fair test. `PICKUP_SPREAD_PER_DAY` is the exception: it was chosen using
  all eight seasons. Choosing it with each season left out gave 0.020 or 0.025 every time, and changed the start-of-week
  error on the season left out by -0.001 ±0.002.
- Only 71% of 2021's final scores can be rebuilt exactly (92% or more for the rest), so trust that season least.

## How low can the error go?

Measured once, by giving the model information nobody has in advance. Start of the week, 816 matchups:

| What the model knows | Error |
| --- | --- |
| Only the past (the app) | 0.222 |
| Every roster move that week | 0.220 |
| How good each player really is that season | 0.217 |
| Who is out for the rest of the week | 0.210 |
| Who plays in every game | 0.187 |
| Moves, quality and who plays | 0.176 |

The rest is mostly luck on the court. Knowing who plays is worth far more than better averages, so injury news is the place
to look for gains. The app's row is from before its early-week confidence was corrected; it now scores 0.220.
- `trades.py` uses the quick estimate behind `find_trades`, not the full simulation, and freezes rosters after a deal.
