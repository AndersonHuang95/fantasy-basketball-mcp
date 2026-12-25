"""MCP tools (read-only) over an ESPN fantasy basketball league.

stdout is the protocol channel under stdio transport, so nothing here may
print; diagnostics go to stderr through ``logging``.
"""

import asyncio
import datetime as dt
import functools
from collections.abc import Callable, Mapping
from importlib.metadata import version
from typing import Annotated, Any

import requests
from espn_api.requests.espn_requests import ESPNAccessDenied, ESPNUnknownError
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import brief
from .analysis import as_of, category_profile, forecast_matchup, make_builder, require_category_league
from .config import SETUP_HINT
from .constants import COUNTING_CATS, NON_STARTING_SLOTS, RATIO_CATS, WINDOW_SUFFIX, Position, StatWindow
from .espn import LeagueCache, LeagueData
from .espn_types import EspnPlayer, EspnTeam
from .instructions import INSTRUCTIONS
from .news import MAX_STORY, attach_news, fetch_player
from .pickups import pickup_status, recommended_players
from .pickups import suggest_pickups as rank_suggestions
from .scores import fetch_score
from .season import MatchupPeriod
from .start_sit import compare_starters as compare
from .start_sit import evaluate_sitting as sitting
from .trade_tools import analyze_trade
from .trade_tools import find_trades as search_trades
from .valuation import Baseline, build_baseline, games_played, per_game
from .waivers import WAIVERS_UNKNOWN
from .week_plan import plan_week as make_plan
from .week_plan import planned_players

TeamIdArg = Annotated[
    int | None, Field(description="ESPN team id (see get_league_overview). Defaults to the user's own team.")
]
WindowArg = Annotated[
    StatWindow,
    Field(
        description=(
            "Per-game stats to use: season, last_7/15/30 days, ESPN's projection, or blend, which mixes "
            "season, projection and recent form at the minutes to expect next, and predicted past weeks best."
        )
    ),
]
ReturnDatesArg = Annotated[
    dict[str, str] | None,
    Field(
        description=(
            "Injury news that overrides ESPN: full player name -> first date available (YYYY-MM-DD). "
            "Use it when the returned assumptions are out of date."
        )
    ),
]

PuntArg = Annotated[
    list[str] | None,
    Field(
        description=(
            "Categories the user has decided to concede, e.g. ['FT%']. Only pass what the user confirmed; "
            "possible_punts in a result is a suggestion to ask about."
        )
    ),
]

mcp = FastMCP(
    "fantasy-basketball",
    instructions=INSTRUCTIONS,
)
# FastMCP has no version argument and would report its own version instead.
mcp._mcp_server.version = version("fantasy-basketball-mcp")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
# The brief changes nothing at ESPN, but it does save a file on this computer.
SAVES_A_FILE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True
)
_cache = LeagueCache()


def _tool(fn: Callable[..., Any], annotations: ToolAnnotations = READ_ONLY) -> Callable[..., Any]:
    """Register a blocking function as a tool that runs in a worker thread.

    espn-api uses blocking HTTP; running it on the event loop would stall the
    MCP connection. ``functools.wraps`` lets FastMCP see the real signature.
    """

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        except ESPNAccessDenied as exc:
            raise RuntimeError(f"ESPN denied access; your login may have expired. {SETUP_HINT}") from exc
        except ESPNUnknownError as exc:
            raise RuntimeError(f"ESPN returned an unexpected error: {exc}") from exc
        except requests.RequestException as exc:
            raise RuntimeError("Could not reach ESPN. Check your connection and try again.") from exc

    return mcp.tool(annotations=annotations)(wrapper)


# --------------------------------------------------------------------------- #
# Helpers                                                                     #
# --------------------------------------------------------------------------- #


def _resolve_team(data: LeagueData, team_id: int | None) -> EspnTeam:
    team_id = team_id if team_id is not None else data.config.team_id
    if team_id is None:
        raise ValueError(
            "No team_id given and no default team is set. Call get_league_overview for team ids."
        )
    team = data.league.get_team_data(team_id)
    if team is None:
        valid = ", ".join(f"{t.team_id}={t.team_name}" for t in data.league.teams)
        raise ValueError(f"Unknown team_id {team_id}. Valid teams: {valid}")
    return team


def _matchup(number: int | None) -> MatchupPeriod | None:
    return MatchupPeriod(number) if number is not None else None


def _league_baseline(data: LeagueData, window: StatWindow) -> Baseline:
    return build_baseline((p for t in data.league.teams for p in t.roster), window, data.categories)


def _iso(epoch_ms: float | None) -> str | None:
    return dt.datetime.fromtimestamp(epoch_ms / 1000, tz=dt.UTC).isoformat() if epoch_ms else None


def _display_stats(stats: Mapping[str, float]) -> dict[str, float]:
    shown = {c: round(stats[c], 2) for c in (*COUNTING_CATS, "TO")}
    for cat, (made, attempted) in RATIO_CATS.items():
        if stats.get(attempted):
            shown[cat] = round(stats[made] / stats[attempted], 3)
    if "MIN" in stats:
        shown["MIN"] = round(stats["MIN"], 1)
    return shown


def _valued_stats(stats: Mapping[str, float], baseline: Baseline) -> dict[str, Any]:
    z = baseline.z(stats)
    return {
        "per_game": _display_stats(stats),
        "z_scores": {c: round(v, 2) for c, v in z.items()},
        "z_total": round(sum(z.values()), 2),
    }


def _player_summary(player: EspnPlayer, window: StatWindow, baseline: Baseline) -> dict[str, Any]:
    stats = per_game(player, window)
    values = (
        _valued_stats(stats, baseline) if stats else {"note": f"No per-game stats for window '{window}'."}
    )
    return {
        "player_id": player.playerId,
        "name": player.name,
        "position": player.position,
        "eligible_positions": [s for s in player.eligibleSlots if s not in NON_STARTING_SLOTS],
        "nba_team": player.proTeam,
        "injury_status": player.injuryStatus,
        "lineup_slot": player.lineupSlot or None,
        "games_played": games_played(player),
        **values,
    }


def _by_value(summary: Mapping[str, Any]) -> float:
    """Sort key that puts players without data last."""
    return float(summary.get("z_total", "-inf"))


# --------------------------------------------------------------------------- #
# Tools                                                                       #
# --------------------------------------------------------------------------- #


@_tool
def get_league_overview() -> dict[str, Any]:
    """League settings, categories, lineup slots, weekly add limits, adds left, and every team's id. Call first."""
    data = _cache.get()
    league, s = data.league, data.league.settings
    return {
        "as_of": data.as_of(),
        "league_name": s.name,
        "season": data.config.year,
        "scoring_type": s.scoring_type,
        "categories": list(data.categories),
        "unsupported_categories": list(data.unsupported_categories),
        "starting_slots": dict(data.slot_counts),
        "roster_spots_excluding_ir": data.roster_spots,
        "team_count": s.team_count,
        "current_matchup_period": league.currentMatchupPeriod,
        "current_scoring_period": league.scoringPeriodId,
        "regular_season_matchups": s.reg_season_count,
        "playoff_teams": s.playoff_team_count,
        "trade_deadline_utc": _iso(s.trade_deadline),
        "uses_faab_waivers": s.faab,
        "my_team_id": data.config.team_id,
        "my_moves": data.move_summary(data.config.team_id),
        "add_limit_by_matchup": data.upcoming_limits(),
        "teams": [{"team_id": t.team_id, "name": t.team_name, "abbrev": t.team_abbrev} for t in league.teams],
    }


@_tool
def get_standings() -> dict[str, Any]:
    """League standings with each team's W-L-T record, ordered by rank."""
    data = _cache.get()
    return {
        "as_of": data.as_of(),
        "standings": [
            {
                "rank": rank,
                "team_id": t.team_id,
                "name": t.team_name,
                "wins": t.wins,
                "losses": t.losses,
                "ties": t.ties,
            }
            for rank, t in enumerate(data.league.standings(), start=1)
        ],
    }


@_tool
def get_team_roster(team_id: TeamIdArg = None, stat_window: WindowArg = "season") -> dict[str, Any]:
    """A team's players with per-game stats, z-scores and injuries, plus a category profile.

    category_profile is what the team's best legal lineup should produce over the next
    seven days, accounting for games, injuries and bench limits, ranked against the league.

    z_scores are per game and league-relative: 0 is an average rostered player, positive helps, TO is
    already flipped. On whether to punt a category: give its rank, what punting frees up, and that it
    leaves 8 categories to win 5 from. The choice is the user's. Only evaluate_trade and find_trades take punt.
    """
    data = _cache.get()
    team = _resolve_team(data, team_id)
    require_category_league(data)
    builder = make_builder(data, stat_window)
    players = [_player_summary(p, stat_window, builder.baseline) for p in team.roster]
    return {
        "as_of": data.as_of(),
        "team": {
            "team_id": team.team_id,
            "name": team.team_name,
            "record": f"{team.wins}-{team.losses}-{team.ties}",
        },
        "stat_window": stat_window,
        "players": sorted(players, key=_by_value, reverse=True),
        "category_profile": category_profile(data, team.team_id, builder),
    }


MatchupArg = Annotated[
    int | None, Field(ge=1, description="Matchup period (week) number. Defaults to the current one.")
]


@_tool
def get_matchup(team_id: TeamIdArg = None, matchup_period: MatchupArg = None) -> dict[str, Any]:
    """Live or final category score for a matchup. For a forecast, use project_matchup."""
    data = _cache.get()
    team = _resolve_team(data, team_id)
    number = _matchup(matchup_period) or data.league.currentMatchupPeriod
    score = fetch_score(data.league, team.team_id, number)
    return {
        "as_of": as_of(data, score),
        "matchup_period": number,
        "my_team": team.team_name,
        "opponent": score.opponent.team_name if score.opponent else "BYE",
        "opponent_team_id": score.opponent.team_id if score.opponent else None,
        "winner": score.winner,
        "categories": {
            cat: {"mine": a["score"], "theirs": b["score"], "result": a["result"]}
            for cat in data.categories
            if (a := score.mine.get(cat)) and (b := score.theirs.get(cat))
        },
    }


@_tool
def project_matchup(
    team_id: TeamIdArg = None,
    matchup_period: MatchupArg = None,
    stat_window: WindowArg = "blend",
    return_dates: ReturnDatesArg = None,
) -> dict[str, Any]:
    """Win probability for a current or future matchup, overall and per category.

    Starts from the live score, then simulates the remaining days: each team sets its best
    legal lineup daily, so injured players and games stuck on the bench do not count.

    category_table has one row per category: both teams' projected totals and your chance of
    winning it, marked as category_table_key explains. Show it as a markdown table (Category | You |
    Opponent | Your chance) with the key under it, and end with strategy. strategy says whether the
    week is close or lopsided and what to do; moves has this matchup's add limit and adds left.

    in_words is the headline: the chance, its range, the confidence level, and any player it depends on.

    availability lists the injured or doubtful players on either team who could swing the matchup, with
    your win chance if each one plays and if he is out. Quote gap for the difference. player_news has the
    latest report on them. One marked on_injured_reserve counts for nothing until his manager activates
    him, so say that he could be back.
    """
    data = _cache.get()
    result = forecast_matchup(
        data, _resolve_team(data, team_id), _matchup(matchup_period), stat_window, return_dates
    )
    return attach_news(data, result, [p["name"] for p in result["availability"]["players"]])


@functools.partial(_tool, annotations=SAVES_A_FILE)
def morning_brief(team_id: TeamIdArg = None) -> dict[str, Any]:
    """A short daily check-in: what changed since the last brief from an earlier day, and what to do today.

    Use it for 'anything I should know today?', 'what changed?' and scheduled morning messages. It saves a small
    file on the user's computer to compare with next time, and changes nothing at ESPN.

    Keep the answer under 100 words, to read on a phone: no category table, and nothing about what did not change.
    Give, in this order: the win chance with its range, its confidence and how it moved; who is newly hurt, back,
    better or worse, on both teams; then to_do, word for word in meaning. If to_do is empty, say plainly that
    there is nothing to do today, and do not suggest optional moves. Add a player from availability only if he
    could swing the matchup, with the win chance if he plays and if he is out.

    Call the other team the opponent, not only by its name. The tool does not measure why the chance moved: games
    played since count too, so say what else changed, but never that one player accounts for the move.

    player_news has the latest report on everyone named; the numbers do not include it. If it argues against a
    pickup in to_do, say so, and call suggest_pickups with that player in avoid. since is null for the first
    brief: say that changes will show from the next day on. If there is a warning, pass it on.
    """
    data = _cache.get()
    result = brief.morning_brief(data, _resolve_team(data, team_id))
    return attach_news(data, result, brief.people(result))


@_tool
def get_free_agents(
    position: Annotated[Position | None, Field(description="Only players eligible at this position.")] = None,
    stat_window: WindowArg = "last_15",
    pool_size: Annotated[
        int, Field(ge=10, le=200, description="How many of the most-owned free agents to fetch and rank.")
    ] = 75,
    limit: Annotated[
        int, Field(ge=1, le=50, description="How many ranked players to return in each list.")
    ] = 20,
) -> dict[str, Any]:
    """Players to add, ranked by recent production rather than ownership.

    free_agents can be added right away. on_waivers cannot: each shows when they clear, and a claim may
    lose to another team. Never suggest a waiver player without that caveat, and for this week's matchup
    skip anyone with no usable games. usable_games_this_matchup counts games not yet started, after any
    waiver and injury return date. To compare z-scores with get_team_roster, use the same stat_window.
    """
    data = _cache.get()
    builder = make_builder(data, stat_window)
    pool = data.league.free_agents(size=pool_size, position=position)
    ranked = sorted(
        (_player_summary(p, stat_window, builder.baseline) | pickup_status(p, builder) for p in pool),
        key=_by_value,
        reverse=True,
    )
    return {
        "as_of": data.as_of(),
        "moves": data.move_summary(data.config.team_id),
        "stat_window": stat_window,
        "position_filter": position,
        "pool_size_searched": len(pool),
        "free_agents": [p for p in ranked if "waivers" not in p][:limit],
        "on_waivers": [p for p in ranked if "waivers" in p][:limit],
        **({} if data.waivers is not None else {"warning": WAIVERS_UNKNOWN}),
    }


@_tool
def get_player(
    name: Annotated[str, Field(min_length=2, description="Player's full name, e.g. 'Jalen Brunson'.")],
) -> dict[str, Any]:
    """One player's season, recent and projected stats plus news. Works for free agents too."""
    data = _cache.get()
    league = data.league
    # player_map holds both name->id and id->name.
    ids = {k.casefold(): v for k, v in league.player_map.items() if isinstance(k, str)}
    player_id = ids.get(name.strip().casefold())
    if player_id is None:
        raise ValueError(f"No NBA player named {name!r} found. Try the full name as ESPN spells it.")
    player = fetch_player(data, player_id)
    if player is None:
        raise ValueError(f"ESPN has no player card for {name!r}.")
    report = (data.injuries or {}).get(player.playerId)
    # One season baseline for every window keeps trends on the same scale.
    baseline = _league_baseline(data, "season")
    windows = {
        window: _valued_stats(stats, baseline)
        for window in WINDOW_SUFFIX
        if (stats := per_game(player, window))
    }
    return {
        "as_of": data.as_of(),
        "player_id": player.playerId,
        "name": player.name,
        "position": player.position,
        "eligible_positions": [s for s in player.eligibleSlots if s not in NON_STARTING_SLOTS],
        "nba_team": player.proTeam,
        "injury_status": player.injuryStatus,
        "earliest_return_date": str(report.return_date) if report else None,
        "injury_comment": report.comment if report else None,
        **(
            {"waivers": w} if (w := pickup_status(player, make_builder(data, "blend")).get("waivers")) else {}
        ),
        "windows": windows,
        "news": [
            {
                "published": n.get("published"),
                "headline": n.get("headline"),
                "story": (n.get("story") or "")[:MAX_STORY],
            }
            for n in (player.news or [])[:5]
        ],
    }


@_tool
def get_recent_activity(
    limit: Annotated[int, Field(ge=1, le=50, description="Number of recent activity items.")] = 25,
) -> dict[str, Any]:
    """Recent league transactions: adds, drops and trades. Shows what rivals are targeting."""
    data = _cache.get()
    return {
        "as_of": data.as_of(),
        "activity": [
            {
                "date_utc": _iso(activity.date),
                "actions": [
                    {"team": getattr(team, "team_name", None), "action": action, "player": player}
                    for team, action, player, _position in activity.actions
                ],
            }
            for activity in data.league.recent_activity(size=limit)
        ],
    }


@_tool
def suggest_pickups(
    position: Annotated[Position | None, Field(description="Only players eligible at this position.")] = None,
    keep: Annotated[list[str] | None, Field(description="Full names of players never to drop.")] = None,
    avoid: Annotated[
        list[str] | None,
        Field(
            description="Full names of free agents to leave out, such as one whose news rules him out. The "
            "gains and the plan are worked out again without them."
        ),
    ] = None,
    team_id: TeamIdArg = None,
    return_dates: ReturnDatesArg = None,
    limit: Annotated[int, Field(ge=1, le=8, description="Suggestions per list.")] = 4,
    matchup_period: Annotated[
        int | None,
        Field(
            ge=1,
            description="Matchup period (week) to plan for. Defaults to the current one; pass the next one to "
            "plan ahead, e.g. on its last day.",
        ),
    ] = None,
) -> dict[str, Any]:
    """The best single add/drop for a matchup, ranked by that matchup's win probability.

    Each suggestion names who to drop, a realistic gain, the cost if the swap is kept all season, and
    whether the player's role is changing. worth_a_move=false means too small to matter. moves shows
    how many adds are left; with none, the suggestions are for reference only. Players under
    on_waivers need a claim that can fail, and only their games after clearing count. For a later
    matchup, timing says when it starts; adds made before then count toward the current one.

    game_dates shows when each player plays. With adds to spare, favor games that come soon, such as a
    back-to-back: once played, the spot can go to the next pickup. realistic_gain assumes the player is
    kept to the end of the matchup, so it undervalues such short stays.

    strategy gives the overall recommendation: push, protect_and_stash, swing or punt. Its plan is the
    best set of moves for the adds left, so plan_week is not needed as well. In lopsided weeks, stashes
    are players to add now for the next matchup, with what each one changes in this one.

    player_news has the latest report on every player named. The numbers do not include it, so check it
    before recommending anyone. If it rules someone out, call again with that player in avoid.

    When recommending a move, give in_words (which categories it helps and hurts with category_odds, the
    overall chance, the rating out of 10), the drop, the cost if kept all season and any waiver date. Write
    numbers as chances (42% to 55%), not bare points. Say so when standing pat is fine. If
    moves.left_this_matchup is 0, lead with that and follow advice, which says whether the limit is weekly
    or for the season. Players listed under interchangeable are equally good; never present one as better.
    """
    data = _cache.get()
    team = _resolve_team(data, team_id)
    result = rank_suggestions(
        data, team, position, keep or [], return_dates, limit, None, _matchup(matchup_period), avoid or []
    )
    return attach_news(data, result, recommended_players(result))


@_tool
def plan_week(
    keep: Annotated[list[str] | None, Field(description="Full names of players never to drop.")] = None,
    avoid: Annotated[
        list[str] | None,
        Field(
            description="Full names of free agents to leave out, such as one who was taken or whose news rules "
            "him out. The schedule is worked out again without them."
        ),
    ] = None,
    team_id: TeamIdArg = None,
    return_dates: ReturnDatesArg = None,
    matchup_period: Annotated[
        int | None,
        Field(ge=1, description="Matchup period (week) to plan for. Defaults to the current one."),
    ] = None,
) -> dict[str, Any]:
    """A dated schedule of pickups for a whole matchup: who to add on which day, and who to drop for them.

    Use it when the user wants a schedule by day, a plan for the whole week, or to stream, meaning to reuse
    a roster spot. For who to add now, or whether the adds left are worth using, call suggest_pickups
    instead: its plan was tested in the middle of a week and this one was not. Call one of the two, not
    both, since they spend the same adds. This tool only advises; the user makes every move in ESPN.

    recommended names the schedule to follow, or is null when there is nothing worth doing; lead with
    advice. any_day may use any spot. one_spot reuses a single spot, so it gives up only one player; offer
    it when the user wants to keep the roster, and say how much win chance that costs.

    Show the recommended schedule's moves as a table, in order: when to make it, add, drop, games. A move
    can be made from make_from until make_before. Making it early is safer, because another team may take
    the player; can_do_today marks those to make now. Call the rest provisional, and say to ask again
    before each one. backup is who to add if the player is gone.

    Give the win chance now and after, players_lost, and if_never_undone. later_weeks_lose_more=true means
    the players dropped are worth more in each later week than this week gains, so warn about it.
    worth_making=false means the gain is too small to tell from luck, so say to hold. Categories under
    worse_odds_in are hurt by the plan, turnovers included: the numbers are chances of winning them.

    player_news has the latest report on every player named. The numbers do not include it. If it rules
    out someone to add, call again with him in avoid before answering.
    """
    data = _cache.get()
    team = _resolve_team(data, team_id)
    result = make_plan(data, team, keep or [], avoid or [], return_dates, _matchup(matchup_period))
    return attach_news(data, result, planned_players(result))


@_tool
def compare_starters(
    players: Annotated[
        list[str],
        Field(
            min_length=2, max_length=5, description="Full names of the user's players competing for one spot."
        ),
    ],
    date: Annotated[
        str | None, Field(description="Day to decide (YYYY-MM-DD) in the current matchup. Defaults to today.")
    ] = None,
    team_id: TeamIdArg = None,
    return_dates: ReturnDatesArg = None,
) -> dict[str, Any]:
    """Who to start or sit: the chance of winning the matchup with each player in the one open spot.

    verdict says whether it matters: coin_flip, lean or clear. start_all means nobody has to sit. Use this
    before recommending who to start, and to answer how much a start/sit choice changes the odds. Open with
    the verdict: say either is fine for a coin_flip, that it is slight for a lean, and the gap for a clear one.
    """
    data = _cache.get()
    result = compare(data, _resolve_team(data, team_id), players, date, return_dates)
    return attach_news(data, result, [option["start"] for option in result["options"]])


@_tool
def evaluate_sitting(
    players: Annotated[
        list[str] | None,
        Field(
            max_length=10,
            description="Full names of players to consider benching. Defaults to every starter.",
        ),
    ] = None,
    date: Annotated[
        str | None, Field(description="Day to decide (YYYY-MM-DD) in the current matchup. Defaults to today.")
    ] = None,
    team_id: TeamIdArg = None,
    return_dates: ReturnDatesArg = None,
) -> dict[str, Any]:
    """Whether to bench someone and leave the spot empty, e.g. to protect a lead in turnovers or FG%.

    Lists what sitting each player does to the chance of winning the matchup and each category. To choose
    between players for one spot, use compare_starters. Name the categories it helps and the ones it puts at
    risk, above all any lead it could cost.
    """
    data = _cache.get()
    return sitting(data, _resolve_team(data, team_id), players, date, return_dates)


@_tool
def evaluate_trade(
    give: Annotated[list[str], Field(min_length=1, max_length=5, description="Players the team would send.")],
    receive: Annotated[
        list[str],
        Field(min_length=1, max_length=5, description="Players it would get, all from one other team."),
    ],
    team_id: TeamIdArg = None,
    stat_window: WindowArg = "blend",
    return_dates: ReturnDatesArg = None,
    punt: PuntArg = None,
) -> dict[str, Any]:
    """Experimental: how a trade changes BOTH teams' chance of winning a typical matchup.

    Reports the rest of the regular season and the playoffs separately, plus each team's strong and
    weak categories. Models starting slots, games, injuries, injured reserve, the player someone must
    drop, and the free agent who fills an opened spot. Always report both sides, with each one's in_words:
    the categories it helps and hurts (category_odds), the overall chance and the rating out of 10. Write
    numbers as chances (42% to 55%), not bare points, and explain why with categories, not z-scores or
    z_total. Changes under 3 points are too close to call.
    """
    data = _cache.get()
    team = _resolve_team(data, team_id)
    result = analyze_trade(data, team, give, receive, stat_window, return_dates, punt or [])
    names = [p["name"] for p in (*result["give"], *result["receive"])]
    return attach_news(data, {"as_of": data.as_of(), **result}, names)


@_tool
def find_trades(
    partner_team_id: Annotated[int | None, Field(description="Only deals with this team.")] = None,
    untouchable: Annotated[
        list[str] | None, Field(description="Players, on any team, to leave out of every deal.")
    ] = None,
    punt: PuntArg = None,
    team_id: TeamIdArg = None,
    return_dates: ReturnDatesArg = None,
    limit: Annotated[int, Field(ge=1, le=8, description="How many deals to return.")] = 4,
) -> dict[str, Any]:
    """Experimental: 1-for-1 and 2-for-2 trades expected to help BOTH teams, with facts for a pitch.

    Ranked by the smaller of the two gains. Expect small edges, and say so. The pitch should be honest
    about what the partner gives up and answer likely_objection. Give both sides' in_words, and explain why
    with categories, not z-scores.
    """
    data = _cache.get()
    if partner_team_id is not None:
        _resolve_team(data, partner_team_id)
    team = _resolve_team(data, team_id)
    result = search_trades(data, team, partner_team_id, untouchable or [], punt or [], return_dates, limit)
    names = [name for deal in result["trades"] for name in (*deal["give"], *deal["receive"])]
    return attach_news(data, {"as_of": data.as_of(), **result}, names)
