"""A small fake ESPN league, shaped like the espn-api objects the server reads."""

import datetime as dt
import json
from types import SimpleNamespace as NS

import keyring
import pytest
from espn_api.basketball.constant import POSITION_MAP, PRO_TEAM_MAP, STATS_MAP
from keyring.backend import KeyringBackend

from fantasy_basketball_mcp import analysis
from fantasy_basketball_mcp.config import Config
from fantasy_basketball_mcp.espn import build_league_data
from fantasy_basketball_mcp.season import NBA_TIMEZONE

YEAR = 2027
OPENING_DAY = dt.date(2026, 10, 20)  # a Tuesday
TODAY = 60  # Friday 2026-12-18
FINAL_PERIOD = 100
NOW = dt.datetime(2026, 12, 18, 12, 0, tzinfo=NBA_TIMEZONE)
IDLE_NBA_TEAM = 30  # plays, but nobody in the fake league is on it
ALL_SLOTS = ("PG", "SG", "SF", "PF", "C", "G", "F", "UT", "BE", "IR")


def tipoff_ms(period, hour=19):
    day = OPENING_DAY + dt.timedelta(days=period - 1)
    return int(dt.datetime(day.year, day.month, day.day, hour, tzinfo=NBA_TIMEZONE).timestamp() * 1000)


def stat_line(scale=1.0, **overrides):
    base = {
        "PTS": 15.0, "REB": 5.0, "AST": 3.5, "STL": 1.0, "BLK": 0.6, "3PM": 1.6, "TO": 1.8,
        "FGM": 5.5, "FGA": 11.8, "FTM": 2.4, "FTA": 3.0, "MIN": 30.0,
    }  # fmt: skip
    return {k: v * scale for k, v in base.items()} | overrides


def make_player(
    pid, name=None, scale=1.0, slots=ALL_SLOTS, status="ACTIVE", slot="UT", team="BOS", gp=25, **stats
):
    avg = stat_line(scale, **stats)
    return NS(
        playerId=pid, name=name or f"Player {pid}", year=YEAR, position="SF", eligibleSlots=list(slots),
        proTeam=team, injuryStatus=status, lineupSlot=slot, expected_return_date=None, news=[],
        stats={f"{YEAR}_total": {"avg": avg, "total": {"GP": gp}}, f"{YEAR}_projected": {"avg": stat_line(1.0)}},
    )  # fmt: skip


def make_team(tid, roster, owner="{AAAAAAAA-0000-0000-0000-000000000000}"):
    return NS(
        team_id=tid, team_name=f"Team {tid}", team_abbrev=f"T{tid}", roster=roster,
        wins=5, losses=3, ties=0, owners=[{"id": owner}],
    )  # fmt: skip


def raw_score(cats):
    """A category score as ESPN sends it, keyed by stat id."""
    ids = {name: stat_id for stat_id, name in STATS_MAP.items()}
    return {"scoreByStat": {ids[c]: {"score": v, "result": "TIE"} for c, v in cats.items()} if cats else None}


# ESPN's prefix for each stat window, and whether a player card has it without being asked.
CARD_WINDOWS = {
    "total": ("00", True), "projected": ("10", True),
    "last_7": ("01", False), "last_15": ("02", False), "last_30": ("03", False),
}  # fmt: skip


def raw_card(player, asked_for=()):
    """A player card as ESPN sends it. Recent windows are left out unless ``asked_for`` by id."""
    ids = {name: stat_id for stat_id, name in STATS_MAP.items()}

    def by_id(stats):
        return {ids[k]: v for k, v in (stats or {}).items() if k in ids}

    splits = []
    for window, (prefix, always) in CARD_WINDOWS.items():
        split = player.stats.get(f"{YEAR}_{window}")
        if split and (always or f"{prefix}{YEAR}" in asked_for):
            splits.append({
                "id": f"{prefix}{YEAR}", "seasonId": YEAR, "scoringPeriodId": 0,
                "averageStats": by_id(split["avg"]), "stats": by_id(split.get("total")) or {"0": 1},
            })  # fmt: skip
    slots = {name: number for number, name in POSITION_MAP.items() if isinstance(number, int)}
    teams = {code: number for number, code in PRO_TEAM_MAP.items()}
    return {
        "id": player.playerId, "lineupSlotId": slots.get(player.lineupSlot), "acquisitionType": [],
        "positionalRanking": 0, "expectedReturnDate": None,
        "player": {
            "id": player.playerId, "fullName": player.name, "defaultPositionId": 3,
            "eligibleSlots": [slots[s] for s in player.eligibleSlots], "proTeamId": teams[player.proTeam],
            "injuryStatus": player.injuryStatus, "stats": splits,
        },
    }  # fmt: skip


def news_item(story, published="2026-12-18T05:00:00Z", headline="Headline", kind="Rotowire"):
    return {"type": kind, "published": published, "headline": headline, "story": story}


class FakeLeague:
    """Four teams; everyone plays for BOS, which plays every other day. Some NBA team plays every day."""

    currentMatchupPeriod = 9
    scoringPeriodId = TODAY
    finalScoringPeriod = FINAL_PERIOD

    def __init__(self):
        self.settings = NS(
            name="Test League", scoring_type="H2H_MOST_CATEGORIES", team_count=4, reg_season_count=15,
            playoff_team_count=4, trade_deadline=0, faab=False, acquisition_limit=-1, matchup_acquisition_limit=4,
        )  # fmt: skip
        games = {str(p): [{"date": tipoff_ms(p)}] for p in range(1, FINAL_PERIOD + 1, 1) if p % 2 == 0}
        every_day = {str(p): [{"date": tipoff_ms(p)}] for p in range(1, FINAL_PERIOD + 1)}
        self.pro_schedule = {2: games, IDLE_NBA_TEAM: every_day}
        self.teams = [
            make_team(t, [make_player(t * 100 + i, scale=1.2 - 0.1 * i) for i in range(4)])
            for t in range(1, 5)
        ]
        self.agents = [make_player(900 + i, f"Agent {i}", scale=0.5 - 0.05 * i, slot="") for i in range(6)]
        self.player_map = {p.name: p.playerId for p in self.everyone()}
        self.news = {}  # player id -> ESPN's news feed
        self.banked = {
            "PTS": 100, "REB": 40, "AST": 25, "STL": 8, "BLK": 5, "3PM": 12, "TO": 14,
            "FGM": 38, "FGA": 80, "FTM": 18, "FTA": 22, "FG%": 0.475, "FT%": 0.818,
        }  # fmt: skip
        self.live = {}  # team id -> score, where it differs from ``banked``
        self.espn_request = NS(
            league_get=self.league_get,
            get_player_card=self.get_player_card,
            get_player_news=self.get_player_news,
        )

    def everyone(self):
        return [*(p for t in self.teams for p in t.roster), *self.agents]

    def get_player_card(self, player_ids, max_scoring_period, additional_filters=None):
        asked_for = additional_filters or ()
        return {"players": [raw_card(p, asked_for) for p in self.everyone() if p.playerId in player_ids]}

    def get_player_news(self, player_id):
        return {"news": {"feed": self.news.get(player_id, [])}}

    def get_team_data(self, team_id):
        return next((t for t in self.teams if t.team_id == team_id), None)

    def standings(self):
        return self.teams

    def league_get(self, params=None, headers=None):
        """ESPN's raw scoreboard. ``live`` holds a team's score during games; None if ESPN sends none."""
        wanted = json.loads(headers["x-fantasy-filter"])["schedule"]["filterMatchupPeriodIds"]["value"][0]
        current = wanted == self.currentMatchupPeriod

        def side(team_id):
            live = self.live.get(team_id, self.banked)
            return {
                "teamId": team_id,
                "cumulativeScore": raw_score(self.banked if wanted <= self.currentMatchupPeriod else None),
                "cumulativeScoreLive": raw_score(live) if current and live is not None else None,
            }

        return {
            "schedule": [
                {"matchupPeriodId": wanted, "winner": "UNDECIDED", "home": side(h), "away": side(a)}
                for h, a in ((1, 2), (3, 4))
            ]
        }

    def free_agents(self, size=50, position=None):
        return self.agents[:size]

    def recent_activity(self, size=25):
        return [NS(date=tipoff_ms(59), actions=[(self.teams[0], "DROPPED", "Player 1", "")])]


def raw_teams(used=1):
    """Each team's moves, as ESPN sends them. ``used`` is for the current matchup."""
    return [
        {
            "id": t,
            "waiverRank": t,
            "transactionCounter": {
                "acquisitions": 10 + used,
                "matchupAcquisitionTotals": {"8": 4, "9": used},
            },
        }
        for t in range(1, 5)
    ]


def league_settings(slots=None):
    return {
        "rosterSettings": {"lineupSlotCounts": slots or {"0": 1, "5": 1, "11": 1, "12": 1, "13": 1, "4": 0}},
        "scoringSettings": {"scoringItems": [{"statId": s} for s in (0, 1, 2, 3, 6, 11, 17, 19, 20)]},
        "scheduleSettings": {"matchupPeriods": {str(i): [i] for i in range(1, 15)}},
        "acquisitionSettings": {
            "acquisitionLimit": -1,
            "matchupAcquisitionLimit": 4 / 7,
            "matchupLimitPerScoringPeriod": True,
        },
    }


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """Forecasts count only games that have not tipped off, so pin "now" to the fake league's today."""
    monkeypatch.setattr(analysis, "now_eastern", lambda: NOW)


@pytest.fixture
def league():
    return FakeLeague()


@pytest.fixture
def data(league):
    return build_league_data(
        league, Config(league_id=1, year=YEAR, team_id=1), league_settings(), raw_teams()
    )


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[service, username] = password

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise keyring.errors.PasswordDeleteError("missing")
        del self.store[service, username]


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    """Never touch the developer's real keychain, config or ESPN account."""
    for name in (
        "ESPN_LEAGUE_ID",
        "ESPN_TEAM_ID",
        "ESPN_S2",
        "ESPN_SWID",
        "ESPN_SEASON",
        "ESPN_CACHE_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    previous, memory = keyring.get_keyring(), MemoryKeyring()
    keyring.set_keyring(memory)
    yield memory
    keyring.set_keyring(previous)
