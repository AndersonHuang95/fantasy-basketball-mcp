# Backtest

Checks whether the forecasts are any good, by replaying past matchups. The server does not use this folder, and it is
not part of the PyPI package.

## Run it

Run `fantasy-basketball-mcp setup` first. Then, from the project root:

```bash
uv run python backtest/download.py 2024 2025 2026
uv run python backtest/measure.py
uv run python backtest/replay.py
uv run python backtest/pickups.py
uv run python backtest/trades.py
```

| Script | What it does |
| --- | --- |
| `download.py` | Saves NBA game logs and your league's lineups and results. Seasons are named by the year they end. |
| `measure.py` | Measures the settings in `constants.py`, next to the values the app uses. |
| `replay.py` | Forecasts each past matchup with the app's real code, then compares with who won. |
| `pickups.py` | Makes the suggested add/drop in each past matchup and checks if it helped. |
| `trades.py` | Tries deals that were never made, then scores them with what the players really did. |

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

## Good to know

- Needs a head-to-head category league. Only the regular season, from matchup 4 on, is replayed.
- `backtest/data/` is gitignored because it holds your league's lineups and results. Team and owner names are not saved.
- Past injury reports are not available, so a run of missed games stands in for them.
- Only the 450 most-owned players are downloaded, judged at the end of the season. Players who faded are missing, so
  `pickups.py` may flatter the results a little.
- Each matchup is forecast twice (full week, and 3 days left), so the two results are related, not independent.
- `measure.py` and `replay.py` use the same seasons, which flatters the results a little. For a fair test, replay a
  season that was not used for measuring.
- `trades.py` uses the quick estimate behind `find_trades`, not the full simulation, and freezes rosters after a deal.
