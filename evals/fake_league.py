"""A made-up league for the evals: 8 teams, 13 players each, and an 18-week season.

Players, teams and results are invented. Only the NBA team codes are real, because ESPN's are fixed.
"""

import datetime as dt
import random
import sys
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import requests
from espn_api.basketball.constant import PRO_TEAM_MAP, STATS_MAP

from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.espn import LeagueData, build_league_data
from fantasy_basketball_mcp.injuries import InjuryReport
from fantasy_basketball_mcp.season import NBA_TIMEZONE
from fantasy_basketball_mcp.waivers import Waiver

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
from conftest import (
    YEAR,
    FakeLeague,
    league_settings,
    make_player,
    make_team,
    news_item,
    raw_score,
    tipoff_ms,
)

Player = SimpleNamespace
MONDAY, WEDNESDAY, FRIDAY, SATURDAY, SUNDAY = 56, 58, 60, 61, 62  # days of matchup 9, December 14 to 20, 2026
MY_TEAM, OPPONENT = 1, 2
LAST_DAY = 125  # the end of matchup 18; matchups 16 to 18 are the playoffs
REGULAR_SEASON = 15
WINDOWS = {"total": 25, "last_30": 13, "last_15": 7, "last_7": 3, "projected": 70}  # games in each
NBA_TEAMS = [team for team, code in PRO_TEAM_MAP.items() if code != "FA"]
CHANCE_OF_A_GAME = 0.47  # per team per day, about 3.3 games a week
TEAM_NAMES = (
    "Baseline Bandits", "Glass Cleaners", "Pick and Rollers", "Triple Doubters",
    "Corner Threes", "Full Court Press", "Sixth Men", "Buzzer Beaters",
)  # fmt: skip
FIRST_NAMES = (
    "Marcus Theo Andre Luka Devon Silas Omar Jalen Reggie Nico Tyrell Emeka Caleb Dante Viktor Isaiah Malik Owen "
    "Terrence Kofi"
).split()
LAST_NAMES = (
    "Whitlock Okafor Brandt Delacroix Hargrove Sissoko Vance Petrov Langford Amadi Castellan Rourke Mbeki Thornton "
    "Novak Bellamy Ashworth Dupree Kessler Yarrow"
).split()
STATS = ("REB", "AST", "STL", "BLK", "3PM", "TO", "FGM", "FGA", "FTM", "FTA")
TYPICAL = {  # per game, in the order of STATS
    "guard": (3.8, 5.8, 1.2, 0.3, 2.3, 2.4, 6.4, 14.2, 2.9, 3.5),
    "wing": (5.0, 2.8, 1.0, 0.5, 2.0, 1.6, 5.4, 11.8, 2.2, 2.8),
    "big": (9.0, 2.0, 0.7, 1.3, 0.6, 1.6, 5.6, 10.2, 2.2, 3.1),
}
SLOTS = {
    "guard": ("PG", "SG", "G", "UT", "BE", "IR"),
    "wing": ("SG", "SF", "PF", "G", "F", "UT", "BE", "IR"),
    "big": ("PF", "C", "F", "UT", "BE", "IR"),
}
POSITION = {"guard": "PG", "wing": "SF", "big": "C"}
# Best player first. The two lists line up.
ROSTER = "guard guard wing big big guard wing wing guard big wing guard big".split()
LINEUP = "PG SG SF C PF G F UT UT UT BE BE BE".split()


class League(FakeLeague):
    finalScoringPeriod = LAST_DAY

    def __init__(self, today: int, seed: int) -> None:
        super().__init__()
        self.scoringPeriodId = today
        self.settings.name, self.settings.team_count = "Sunday Hoops", len(TEAM_NAMES)
        self.settings.reg_season_count = REGULAR_SEASON
        self.pro_schedule = {team: _schedule(team) for team in NBA_TEAMS}
        self.rng = random.Random(seed)  # noqa: S311 - made-up players, not cryptography
        names = [f"{first} {last}" for first in FIRST_NAMES for last in LAST_NAMES]
        self.rng.shuffle(names)
        self.names = iter(names)
        self.teams = [self._team(number) for number in range(1, len(TEAM_NAMES) + 1)]
        self.agents = [
            self._player(900 + i, 0.72 - 0.012 * i, ("guard", "wing", "big")[i % 3], "") for i in range(30)
        ]
        self.player_map = {p.name: p.playerId for p in self.everyone()}
        self.banked = line(0)
        self.injuries: dict[int, InjuryReport] = {}
        self.waivers: dict[int, Waiver] = {}
        self.sends_live_scores = True
        self.sends_news = True

    def _team(self, number: int) -> Any:
        roster = [
            self._player(number * 100 + i, 1.3 - 0.055 * i, kind, slot)
            for i, (kind, slot) in enumerate(zip(ROSTER, LINEUP, strict=True))
        ]
        team = make_team(number, roster)
        team.team_name = TEAM_NAMES[number - 1]
        team.wins, team.losses = (6, 2) if number <= 4 else (2, 6)
        return team

    def _player(self, player_id: int, scale: float, kind: str, slot: str) -> Player:
        averages = {
            stat: value * scale * self.rng.uniform(0.85, 1.15)
            for stat, value in zip(STATS, TYPICAL[kind], strict=True)
        }
        player = make_player(
            player_id,
            next(self.names),
            slots=SLOTS[kind],
            slot=slot,
            team=PRO_TEAM_MAP[self.rng.choice(NBA_TEAMS)],
        )
        player.position = POSITION[kind]
        player.stats = {
            f"{YEAR}_{window}": {"avg": _consistent({**averages, "MIN": 30.0}), "total": {"GP": games}}
            for window, games in WINDOWS.items()
        }
        return player

    # -- Changing the situation ------------------------------------------- #

    def mine(self) -> list[Player]:
        return self.teams[MY_TEAM - 1].roster

    def theirs(self) -> list[Player]:
        return self.teams[OPPONENT - 1].roster

    def starting_spots(self) -> list[str]:
        return [name for name, count in self.data(at(MONDAY, 0)).slot_counts.items() for _ in range(count)]

    def hurt(self, player: Player, status: str, back: dt.date, comment: str) -> None:
        player.injuryStatus = status
        self.injuries[player.playerId] = InjuryReport(back, comment)

    def report(self, player: Player, when: dt.datetime, headline: str, story: str) -> None:
        """A written news report on a player."""
        published = when.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.news[player.playerId] = [news_item(story, published, headline)]

    def play_for_team_with(self, games: int, players: Iterable[Player], days: Iterable[int]) -> None:
        """Move players to NBA teams with about this many games on ``days``."""
        days = list(days)
        counts = {team: sum(str(d) in self.pro_schedule[team] for d in days) for team in NBA_TEAMS}
        nearest = sorted(NBA_TEAMS, key=lambda team: abs(counts[team] - games))[:5]
        for i, player in enumerate(players):
            player.proTeam = PRO_TEAM_MAP[nearest[i % len(nearest)]]

    # -- What ESPN would send ---------------------------------------------- #

    def league_get(self, params: Any = None, headers: Any = None) -> dict[str, Any]:
        period = super().league_get(params, headers)["schedule"][0]["matchupPeriodId"]

        def side(number: int, other: int) -> dict[str, Any]:
            if period > self.currentMatchupPeriod:  # not started, so ESPN has no score yet
                return {"teamId": number, "cumulativeScore": raw_score({}), "cumulativeScoreLive": None}
            score, against = (self.live.get(n, self.banked) for n in (number, other))
            raw = raw_score(score)
            for stat, entry in raw["scoreByStat"].items():
                name = STATS_MAP[stat]
                lead = (score[name] - against[name]) * (-1 if name == "TO" else 1)
                entry["result"] = "WIN" if lead > 0 else "LOSS" if lead < 0 else "TIE"
            live = raw if self.sends_live_scores else None
            return {"teamId": number, "cumulativeScore": raw, "cumulativeScoreLive": live}

        return {
            "schedule": [
                {
                    "matchupPeriodId": period,
                    "winner": "UNDECIDED",
                    "home": side(n, n + 1),
                    "away": side(n + 1, n),
                }
                for n in range(1, len(self.teams), 2)
            ]
        }

    def get_player_news(self, player_id: int) -> dict[str, Any]:
        if not self.sends_news:
            raise requests.ConnectionError("The fake ESPN news is down.")
        return super().get_player_news(player_id)

    def standings(self) -> list[Any]:
        return sorted(self.teams, key=lambda team: -team.wins)

    def data(self, now: dt.datetime, adds_used: int = 1) -> LeagueData:
        slots = {"0": 1, "1": 1, "2": 1, "3": 1, "4": 1, "5": 1, "6": 1, "11": 3, "12": 3, "13": 1}
        settings = league_settings(slots)
        settings["scheduleSettings"]["matchupPeriods"] = {str(week): [week] for week in range(1, 19)}
        moves = [
            {
                "id": team.team_id,
                "waiverRank": team.team_id,
                "transactionCounter": {
                    "acquisitions": 20 + adds_used,
                    "matchupAcquisitionTotals": {"8": 3, "9": adds_used},
                },
            }
            for team in self.teams
        ]
        config = Config(league_id=1, year=YEAR, team_id=MY_TEAM)
        return build_league_data(self, config, settings, moves, self.injuries, self.waivers, now)


def _schedule(team: int) -> dict[str, list[dict[str, int]]]:
    """The same for every situation, and different for every NBA team."""
    return {
        str(day): [{"date": tipoff_ms(day)}]
        for day in range(1, LAST_DAY + 1)
        if random.Random(team * 1000 + day).random() < CHANCE_OF_A_GAME  # noqa: S311 - as above
    }


def at(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, 14, hour, minute, tzinfo=NBA_TIMEZONE) + dt.timedelta(days=day - MONDAY)


def date_of(day: int) -> dt.date:
    return at(day, 12).date()


def change(players: Iterable[Player], windows: Iterable[str] = WINDOWS, **factors: float) -> None:
    """Multiply stats, e.g. ``AST=1.3``. ``ALL`` covers everything, minutes included."""
    everything = factors.pop("ALL", 1.0)
    for player in players:
        for window in windows:
            split = player.stats[f"{YEAR}_{window}"]
            split["avg"] = _consistent(
                {k: v * everything * factors.get(k, 1.0) for k, v in split["avg"].items()}
            )


def _consistent(stats: dict[str, float]) -> dict[str, float]:
    """Points follow from shots, and nobody makes more than they take."""
    fgm = min(stats["FGM"], 0.65 * stats["FGA"])
    ftm = min(stats["FTM"], 0.95 * stats["FTA"])
    threes = min(stats["3PM"], 0.8 * fgm)
    return {**stats, "FGM": fgm, "FTM": ftm, "3PM": threes, "PTS": 2 * fgm + threes + ftm}


def line(share: float, **exact: float) -> dict[str, float]:
    """A team's score so far: ``share`` of a typical week, except for the stats given exactly."""
    typical = {
        "REB": 215, "AST": 130, "STL": 38, "BLK": 22, "TO": 74, 
        "FGM": 222, "FGA": 470, "FTM": 90, "FTA": 112, "3PM": 66,
    }  # fmt: skip
    score = {stat: float(round(value * share)) for stat, value in typical.items()} | exact
    score["PTS"] = exact.get("PTS", 2 * score["FGM"] + score["3PM"] + score["FTM"])
    score["FG%"] = score["FGM"] / score["FGA"] if score["FGA"] else 0.0
    score["FT%"] = score["FTM"] / score["FTA"] if score["FTA"] else 0.0
    return score
