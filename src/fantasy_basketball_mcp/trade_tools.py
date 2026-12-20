"""Use cases behind the trade tools: judging one deal, and finding new ones."""

import datetime as dt
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .analysis import make_builder, notes_by_name, require_category_league
from .constants import (
    REPLACEMENT_POOL_SIZE,
    REPLACEMENT_SAMPLE,
    SIMULATIONS,
    STRONG_CATEGORY,
    WEAK_CATEGORY,
    StatWindow,
)
from .espn import LeagueData
from .espn_types import EspnLeague, EspnPlayer, EspnTeam
from .outlook import OutlookBuilder
from .plain import RATING_SCALE, in_words
from .projection import PlayerOutlook
from .season import DAYS_PER_WEEK, MatchupPeriod, ScoringPeriod
from .simulation import MatchupOdds
from .trade import RosterFit, RosterRules, SeasonModel, SideResult, TimeFrame, fit_roster, swap, verdict
from .trade_search import Candidate, search, typical_week
from .waivers import WAIVERS_UNKNOWN

FINALISTS = 14  # deals from the quick search that get the full simulation
FINALISTS_PER_PARTNER = 2
FINDER_SIMULATIONS = 1500
MIN_SHARED_GAIN = 0.01  # less than this is not a reason for anyone to trade
RELIABILITY = (
    "On past seasons the predicted direction was right 82% of the time for changes of 6 points or more, but "
    "only 57% below 3."
)


def season_frames(data: LeagueData, today: ScoringPeriod) -> tuple[TimeFrame, ...]:
    """What is left after today: the regular season, then the playoffs.

    Finished parts are left out. So are the last few days of the regular season if the
    playoffs follow: one or two days say too little about a typical matchup.
    """
    last_regular = data.league.settings.reg_season_count
    frames = []
    for name, is_playoffs in (("regular_season", False), ("playoffs", True)):
        matchups = [
            _days(data, mp)
            for mp in sorted(data.calendar.matchup_weeks)
            if (mp > last_regular) == is_playoffs
        ]
        matchups = [days for days in matchups if days]
        left = tuple(d for days in matchups for d in days if d > today)
        if left:
            length = round(sum(map(len, matchups)) / len(matchups) / DAYS_PER_WEEK) or 1
            frames.append(TimeFrame(name, left, length * DAYS_PER_WEEK))
    if len(frames) > 1 and len(frames[0].periods) < DAYS_PER_WEEK:
        frames = frames[1:]
    return tuple(frames)


def _days(data: LeagueData, matchup: MatchupPeriod) -> tuple[ScoringPeriod, ...]:
    try:
        return data.calendar.days_in_matchup(matchup)
    except ValueError:  # scheduled after ESPN's last scoring day
        return ()


# --------------------------------------------------------------------------- #
# What both tools need to know about the league                               #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TradeDesk:
    """Every roster, and a season model for each stretch that is left."""

    data: LeagueData
    builder: OutlookBuilder
    rosters: Mapping[int, tuple[PlayerOutlook, ...]]
    free_agents: tuple[PlayerOutlook, ...]
    rules: RosterRules
    models: tuple[SeasonModel, ...]
    notes: Mapping[int, dict[str, str]]  # team id -> player -> assumption

    @classmethod
    def open(
        cls, data: LeagueData, builder: OutlookBuilder, pool: Sequence[EspnPlayer], simulations: int
    ) -> "TradeDesk":
        built = {t.team_id: builder.build_all(t.roster) for t in data.league.teams}
        rosters = {tid: players for tid, (players, _) in built.items()}
        rules = RosterRules(data.slot_counts, data.roster_spots, data.ir_spots)
        # Only healthy players who can be added today are realistic pickups for an empty
        # spot; a waiver claim can lose to another team.
        available = [p for p in pool if p.playerId not in (data.waivers or {})]
        free_agents = tuple(
            replace(o, on_ir=False)
            for o, _ in map(builder.build, available)
            if o.available_from <= builder.today and not o.missed_games
        )
        fits = {
            tid: fit_roster(players, rules, free_agents, builder.today) for tid, players in rosters.items()
        }
        frames = season_frames(data, builder.today)
        if not frames:
            raise ValueError("No days left in the season to evaluate a trade over.")
        return cls(
            data,
            builder,
            rosters,
            free_agents,
            rules,
            tuple(SeasonModel(fits, rules, frame, data.categories, simulations) for frame in frames),
            {tid: notes_by_name(notes) for tid, (_, notes) in built.items()},
        )

    def judge(
        self,
        team_id: int,
        partner_id: int,
        outgoing: Sequence[PlayerOutlook],
        incoming: Sequence[PlayerOutlook],
        punted: Collection[str] = (),
    ) -> "TradeSide":
        """One team before and after. With ``punted``, its players are rated without those categories."""
        roster, arriving = (
            tuple(_without(p, punted) for p in group) for group in (self.rosters[team_id], incoming)
        )
        free_agents = [_without(p, punted) for p in self.free_agents]
        before = fit_roster(roster, self.rules, free_agents, self.builder.today)
        traded = swap(roster, outgoing, arriving, self.rules.ir_spots)
        after = fit_roster(traded, self.rules, free_agents, self.builder.today)
        others = (team_id, partner_id)
        return TradeSide(
            after,
            {
                model.frame.name: SideResult(
                    model.odds(team_id, before, others, punted), model.odds(team_id, after, others, punted)
                )
                for model in self.models
            },
        )


@dataclass(frozen=True)
class TradeSide:
    """One team's result in each time frame, and what happens to its roster."""

    fit: RosterFit
    results: Mapping[str, SideResult]

    @property
    def headline(self) -> SideResult:
        """The regular season, or the playoffs once it is over."""
        return next(iter(self.results.values()))


def _without(player: PlayerOutlook, punted: Collection[str]) -> PlayerOutlook:
    ignored = sum(player.category_values.get(c, 0.0) for c in punted)
    return replace(player, value=player.value - ignored) if punted else player


def check_punts(punt: Sequence[str], categories: Sequence[str]) -> tuple[str, ...]:
    known = {c.casefold(): c for c in categories}
    unknown = [c for c in punt if c.strip().casefold() not in known]
    if unknown:
        raise ValueError(f"Not a category in this league: {', '.join(unknown)}. Use {', '.join(categories)}.")
    punted = tuple(dict.fromkeys(known[c.strip().casefold()] for c in punt))
    if len(punted) * 2 >= len(categories):
        raise ValueError("Punting half the categories or more leaves no way to win a matchup.")
    return punted


# --------------------------------------------------------------------------- #
# Judging one trade                                                           #
# --------------------------------------------------------------------------- #


def find_rostered(league: EspnLeague, query: str) -> tuple[EspnTeam, EspnPlayer]:
    """``(team, player)`` by exact name, then by unique partial match."""
    needle = query.strip().casefold()
    pairs = [(t, p) for t in league.teams for p in t.roster]
    matches = [(t, p) for t, p in pairs if p.name.casefold() == needle] or [
        (t, p) for t, p in pairs if needle and needle in p.name.casefold()
    ]
    if not matches:
        raise ValueError(f"No rostered player matches {query!r}. Free agents cannot be traded.")
    if len(matches) > 1:
        options = ", ".join(f"{p.name} ({t.team_name})" for t, p in matches)
        raise ValueError(f"{query!r} is ambiguous: {options}. Use the full name.")
    return matches[0]


def _resolve_trade(
    league: EspnLeague, team: EspnTeam, give: Sequence[str], receive: Sequence[str]
) -> tuple[EspnTeam, list[EspnPlayer], list[EspnPlayer]]:
    giving = [find_rostered(league, q) for q in give]
    for owner, player in giving:
        if owner.team_id != team.team_id:
            raise ValueError(f"{player.name} is on {owner.team_name}, not {team.team_name}.")
    receiving = [find_rostered(league, q) for q in receive]
    partners = {owner.team_id: owner for owner, _ in receiving}
    if team.team_id in partners:
        raise ValueError("One of the players to receive is already on this team.")
    if len(partners) > 1:
        names = ", ".join(o.team_name for o in partners.values())
        raise ValueError(f"A trade has one partner, but these players are on: {names}.")
    outgoing, incoming = [p for _, p in giving], [p for _, p in receiving]
    for group in (outgoing, incoming):
        if len({p.playerId for p in group}) != len(group):
            raise ValueError("The same player is listed twice.")
    return next(iter(partners.values())), outgoing, incoming


def analyze_trade(
    data: LeagueData,
    team: EspnTeam,
    give: Sequence[str],
    receive: Sequence[str],
    window: StatWindow,
    return_dates: Mapping[str, str] | None,
    punt: Sequence[str] = (),
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    partner, outgoing, incoming = _resolve_trade(data.league, team, give, receive)
    punted = check_punts(punt, data.categories)
    pool = data.league.free_agents(size=REPLACEMENT_POOL_SIZE)
    desk = TradeDesk.open(data, make_builder(data, window, return_dates, pool, now), pool, SIMULATIONS)
    by_id = {p.player_id: p for roster in desk.rosters.values() for p in roster}
    for player in (*outgoing, *incoming):
        if not any(by_id[player.playerId].components.values()):
            raise ValueError(f"No stats for {player.name}; try stat_window='season' or 'projected'.")

    sent, received = ([by_id[p.playerId] for p in group] for group in (outgoing, incoming))
    mine = desk.judge(team.team_id, partner.team_id, sent, received, punted)
    theirs = desk.judge(partner.team_id, team.team_id, received, sent)
    best = sorted((p.value for p in desk.free_agents), reverse=True)[:REPLACEMENT_SAMPLE]
    replacement = sum(best) / len(best) if best else 0.0

    def describe(player: EspnPlayer) -> dict[str, Any]:
        outlook = by_id[player.playerId]
        return {
            "name": player.name,
            "injury_status": player.injuryStatus,
            "z_total": round(outlook.value, 2),
            "value_over_replacement": round(outlook.value - replacement, 2),
        }

    moved = {p.name for side in (mine, theirs) for p in (*side.fit.dropped, *side.fit.added)}
    affected = moved | {p.name for p in (*outgoing, *incoming)}
    notes = desk.notes[team.team_id] | desk.notes[partner.team_id]
    return {
        "verdict": verdict(mine.headline, theirs.headline),
        "basis": (
            "Chance of winning a typical matchup against the average team outside the deal, from tomorrow on, with "
            f"the best legal daily lineup. Ties count as half a win. {RELIABILITY} in_words covers the regular "
            f"season (the playoffs once it is over); {RATING_SCALE}"
            + ("" if data.waivers is not None else f" {WAIVERS_UNKNOWN}")
        ),
        "stat_window": window,
        "punting": list(punted),
        "my_team": {"name": team.team_name, **side_report(mine, data.categories, punted)},
        "partner": {
            "team_id": partner.team_id,
            "name": partner.team_name,
            **side_report(theirs, data.categories),
        },
        "give": [describe(p) for p in outgoing],
        "receive": [describe(p) for p in incoming],
        "replacement_level_z": round(replacement, 2),
        "assumptions": {name: note for name, note in notes.items() if name in affected},
        "other_injury_assumptions": {name: note for name, note in notes.items() if name not in affected},
        "unsupported_categories": list(data.unsupported_categories),
    }


def category_share(odds: MatchupOdds, category: str) -> float:
    return odds.category_win[category] + odds.category_tie[category] / 2


def build_of(odds: MatchupOdds, categories: Sequence[str]) -> dict[str, list[str]]:
    """Which categories a team usually wins, usually loses, or fights over."""
    build: dict[str, list[str]] = {"strong": [], "close": [], "weak": []}
    for category in categories:
        share = category_share(odds, category)
        kind = "strong" if share >= STRONG_CATEGORY else "weak" if share < WEAK_CATEGORY else "close"
        build[kind].append(category)
    return build


def side_report(
    side: TradeSide, categories: Sequence[str], punted: Collection[str] | None = None
) -> dict[str, Any]:
    """``punted`` is None for a team whose plans we cannot know."""
    before, after = side.headline.before, side.headline.after
    build = build_of(before, categories)
    possible = [c for c in build["weak"] if c not in (punted or ())]
    whose = "your" if punted is not None else "their"
    return {
        "in_words": in_words(before, after, categories, whose=whose),
        **{name: _frame_report(result, categories) for name, result in side.results.items()},
        "build": {"before": build, "after": build_of(after, categories)},
        **({"possible_punts": possible} if punted is not None else {}),
        "must_drop": [p.name for p in side.fit.dropped],
        "fills_open_spot_with": [p.name for p in side.fit.added],
        "drops_later": [
            f"{gone.name}, when due back from injured reserve"
            if gone.player_id == back.player_id
            else f"{gone.name}, when {back.name} returns from injured reserve"
            for gone, back in side.fit.dropped_later
        ],
    }


def _frame_report(result: SideResult, categories: Sequence[str]) -> dict[str, Any]:
    before, after = result.before, result.after
    return {
        "win_probability": {
            "before": round(before.win_share, 3),
            "after": round(after.win_share, 3),
            "change": round(result.win_delta, 3),
        },
        "expected_categories_won": {
            "before": round(before.expected_categories, 2),
            "after": round(after.expected_categories, 2),
        },
        "category_win_probability_change": {
            c: round(category_share(after, c) - category_share(before, c), 3) for c in categories
        },
    }


# --------------------------------------------------------------------------- #
# Finding trades                                                              #
# --------------------------------------------------------------------------- #


def find_trades(
    data: LeagueData,
    team: EspnTeam,
    partner_id: int | None,
    untouchable: Sequence[str],
    punt: Sequence[str],
    return_dates: Mapping[str, str] | None,
    limit: int,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    require_category_league(data)
    punted = check_punts(punt, data.categories)
    if partner_id == team.team_id:
        raise ValueError("A team cannot trade with itself.")
    off_limits = {find_rostered(data.league, name)[1].playerId for name in untouchable}
    pool = data.league.free_agents(size=REPLACEMENT_POOL_SIZE)
    builder = make_builder(data, "blend", return_dates, pool, now)
    desk = TradeDesk.open(data, builder, pool, FINDER_SIMULATIONS)

    frame = desk.models[0].frame
    weeks = {p.player_id: typical_week(p, frame) for roster in desk.rosters.values() for p in roster}
    rosters = {
        tid: tuple(_without(p, punted if tid == team.team_id else ()) for p in roster)
        for tid, roster in desk.rosters.items()
    }
    partners = None if partner_id is None else (partner_id,)
    found = list(search(team.team_id, rosters, weeks, data.categories, punted, partners, off_limits))
    per_partner = FINALISTS if partner_id is not None else FINALISTS_PER_PARTNER
    finalists = pick_finalists(found, per_partner)

    by_id = {p.player_id: p for roster in desk.rosters.values() for p in roster}

    def judge(deal: Candidate) -> tuple[TradeSide, TradeSide]:
        # The search rated my players without my punts; the partner still values them in full.
        give, receive = ([by_id[p.player_id] for p in side] for side in (deal.give, deal.receive))
        return (
            desk.judge(team.team_id, deal.partner_id, give, receive, punted),
            desk.judge(deal.partner_id, team.team_id, receive, give),
        )

    def shared_gain(sides: tuple[TradeSide, TradeSide]) -> float:
        """The smaller gain, or a loss if either team does worse in any part of the season."""
        worst = min(result.win_delta for side in sides for result in side.results.values())
        return min(worst, 0.0) or min(side.headline.win_delta for side in sides)

    judged = {deal: judge(deal) for deal in finalists}
    checked = [(deal, shared_gain(sides)) for deal, sides in judged.items()]
    good = sorted(
        ((d, gain) for d, gain in checked if gain >= MIN_SHARED_GAIN), key=lambda x: x[1], reverse=True
    )[:limit]
    teams = {t.team_id: t for t in data.league.teams}
    season = {p.playerId: p for t in data.league.teams for p in t.roster}
    looks = make_builder(data, "season", now=builder.now)

    def describe(deal: Candidate) -> dict[str, Any]:
        mine, theirs = judged[deal]
        partner = teams[deal.partner_id]
        return {
            "partner": {"team_id": partner.team_id, "name": partner.team_name},
            "give": [p.name for p in deal.give],
            "receive": [p.name for p in deal.receive],
            "my_team": side_report(mine, data.categories, punted),
            "partner_team": side_report(theirs, data.categories),
            "pitch": _pitch(deal, theirs, data.categories, season, looks),
        }

    return {
        "trades": [describe(deal) for deal, _ in good],
        "deals_searched": len(found),
        "summary": (
            f"{len(good)} deal(s) with a possible small edge for both teams. Under 3 points is too close to call."
            if good
            else "No 1-for-1 or 2-for-2 deal helps both teams right now. That is common."
        ),
        "basis": (
            "Ranked by the smaller of the two gains, in the chance to win a typical matchup. Expect small edges: "
            "such deals on past seasons really gave each side under 1 point on average, and both gained in only 12%. "
            "Injured players are not offered."
        ),
        "punting": list(punted),
        "unsupported_categories": list(data.unsupported_categories),
    }


def pick_finalists(found: Sequence[Candidate], per_partner: int) -> list[Candidate]:
    """The most balanced deals, without letting one partner fill the list."""
    chosen: list[Candidate] = []
    for deal in sorted(found, key=lambda c: c.shared_gain, reverse=True):
        if deal.shared_gain <= 0 or len(chosen) == FINALISTS:
            break
        if sum(c.partner_id == deal.partner_id for c in chosen) < per_partner:
            chosen.append(deal)
    return chosen


def _pitch(
    deal: Candidate,
    partner: TradeSide,
    categories: Sequence[str],
    players: Mapping[int, EspnPlayer],
    looks: OutlookBuilder,
) -> dict[str, Any]:
    """Facts for an honest offer. Managers judge by season averages, so show how it looks to them."""
    result = partner.headline
    change = {
        c: round(category_share(result.after, c) - category_share(result.before, c), 3) for c in categories
    }
    weak = build_of(result.before, categories)["weak"]
    gives_up, gets = (
        round(sum(looks.build(players[p.player_id])[0].value for p in side), 2)
        for side in (deal.receive, deal.give)
    )
    return {
        "partner_gains": {c: v for c, v in change.items() if v >= 0.02},
        "partner_gives_up": {c: v for c, v in change.items() if v <= -0.02},
        "helps_weak_categories": [c for c in weak if change[c] >= 0.02],
        "season_rating_they_give_up": gives_up,
        "season_rating_they_get": gets,
        "likely_objection": (
            "By season averages they give up the better side, so expect a 'no' at first glance."
            if gives_up > gets + 0.5
            else "By season averages the deal looks even or better for them; they may ask why you offer it."
        ),
    }
