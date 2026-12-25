"""The morning brief: what changed since an earlier day, and what to do today."""

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from . import brief_store
from .analysis import forecast_matchup
from .brief_store import PlayerThen, Snapshot
from .constants import COIN_FLIP_GAP
from .espn import LeagueData
from .espn_types import EspnTeam
from .lineup_check import check_lineup
from .outlook import HEALTHY_STATUSES, OUT_STATUS
from .pickups import suggest_pickups

PICKUPS_CONSIDERED = 3
CATEGORY_MOVED = 0.10  # a smaller change in a category's chance is not worth a line in a brief
CATEGORIES_SHOWN = 3
RETURN_MOVED_DAYS = 3  # ESPN nudges return dates by a day or two all the time
NOT_SAVED = "This brief could not be saved, so tomorrow's will not know what changed since today."
BASIS = (
    "changes compares with the last brief from an earlier day (since), so asking twice in a day gives the same "
    "answer. to_do lists only moves worth making. lineup compares the lineup set in ESPN with the best one for "
    "today only; win_probability already assumes the best one, so never add the two."
)


def morning_brief(data: LeagueData, team: EspnTeam, now: dt.datetime | None = None) -> dict[str, Any]:
    """One team's day. Saves a snapshot, so that a later day's brief can say what changed."""
    forecast = forecast_matchup(data, team, None, "blend", None, now)
    lineup = check_lineup(data, team, now)
    pickups = _pickups(suggest_pickups(data, team, None, (), None, PICKUPS_CONSIDERED, now))
    snapshot = take_snapshot(data, team, forecast)
    key = brief_store.team_key(data.config, team.team_id)
    earlier = brief_store.load_before(key, snapshot.date)
    changes = compare(earlier, snapshot) if earlier else None
    saved = brief_store.save(key, snapshot)
    to_do = [
        *([lineup["in_words"]] if lineup["verdict"] == "change" else []),
        *([pickups["in_words"]] if pickups["worth_it"] else []),
    ]
    return {
        "as_of": forecast["as_of"],
        "date": snapshot.date,
        "since": earlier.date if earlier else None,
        "in_words": " ".join(
            (forecast["in_words"], _news_in_words(earlier, changes), _to_do_in_words(to_do))
        ),
        "to_do": to_do,
        "changes": changes,
        "matchup_period": forecast["matchup_period"],
        "opponent": forecast["opponent"]["name"],
        "days_remaining": forecast["days_remaining"],
        "win_probability": forecast["win_probability"],
        "confidence": forecast["confidence"],
        "availability": forecast["availability"],
        "lineup": lineup,
        "pickups": pickups,
        "assumptions": {**forecast["my_team"]["assumptions"], **forecast["opponent"]["assumptions"]},
        "basis": BASIS,
        **({} if saved else {"warning": NOT_SAVED}),
    }


def people(brief: Mapping[str, Any]) -> list[str]:
    """Everyone the brief names, most important first, to look up their news."""
    changes = brief["changes"] or {"my_players": [], "opponent_players": []}
    return list(
        dict.fromkeys(
            (
                *brief["pickups"]["players"],
                *brief["lineup"]["start"],
                *brief["lineup"]["sit"],
                *(p["name"] for p in changes["my_players"]),
                *(p["name"] for p in brief["availability"]["players"]),
                *(p["name"] for p in changes["opponent_players"]),
            )
        )
    )


# --------------------------------------------------------------------------- #
# What changed                                                                #
# --------------------------------------------------------------------------- #


def take_snapshot(data: LeagueData, team: EspnTeam, forecast: Mapping[str, Any]) -> Snapshot:
    opponent = data.league.get_team_data(forecast["opponent"]["team_id"])
    return Snapshot(
        date=data.calendar.date_of(data.league.scoringPeriodId).isoformat(),
        matchup_period=forecast["matchup_period"],
        opponent_id=forecast["opponent"]["team_id"],
        win_chance=forecast["win_probability"],
        categories=forecast["category_win_probability"],
        mine=_players(data, team),
        theirs=_players(data, opponent) if opponent else {},
    )


def _players(data: LeagueData, team: EspnTeam) -> dict[int, PlayerThen]:
    reports = data.injuries or {}
    return {
        p.playerId: PlayerThen(
            p.name,
            p.injuryStatus or "ACTIVE",
            reports[p.playerId].return_date.isoformat() if p.playerId in reports else None,
        )
        for p in team.roster
    }


def compare(then: Snapshot, now: Snapshot) -> dict[str, Any]:
    same = (then.matchup_period, then.opponent_id) == (now.matchup_period, now.opponent_id)
    change = round(now.win_chance - then.win_chance, 3)
    return {
        "new_matchup": not same,
        "win_chance": (
            {
                "was": then.win_chance,
                "now": now.win_chance,
                "change": change,
                **(_categories_moved(then, now) if abs(change) >= COIN_FLIP_GAP else {}),
            }
            if same
            else None
        ),
        "my_players": _health_changes(then.mine, now.mine),
        "opponent_players": _health_changes(then.theirs, now.theirs) if same else [],
        "my_moves": _roster_moves(then.mine, now.mine),
        "opponent_moves": _roster_moves(then.theirs, now.theirs) if same else {"added": [], "dropped": []},
    }


def _categories_moved(then: Snapshot, now: Snapshot) -> dict[str, dict[str, str]]:
    """The few whose chance moved most, split by direction so that a gain is not read out as a loss."""
    moved = {c: (then.categories[c], chance) for c, chance in now.categories.items() if c in then.categories}
    ranked = sorted(moved.items(), key=lambda item: abs(item[1][1] - item[1][0]), reverse=True)
    big = [
        (c, was, is_now)
        for c, (was, is_now) in ranked[:CATEGORIES_SHOWN]
        if abs(is_now - was) >= CATEGORY_MOVED
    ]
    return {
        "better_odds_in": {c: f"{was:.0%} → {is_now:.0%}" for c, was, is_now in big if is_now > was},
        "worse_odds_in": {c: f"{was:.0%} → {is_now:.0%}" for c, was, is_now in big if is_now < was},
    }


def _health_changes(then: Mapping[int, PlayerThen], now: Mapping[int, PlayerThen]) -> list[dict[str, Any]]:
    """Players on the team both days whose health changed."""
    return [
        {
            "name": player.name,
            "change": change,
            "was": then[i].status,
            "now": player.status,
            **({"earliest_return": player.back} if player.back and _severity(player.status) else {}),
        }
        for i, player in now.items()
        if i in then and (change := _health_change(then[i], player))
    ]


def _severity(status: str) -> int:
    return 0 if status in HEALTHY_STATUSES else 2 if status == OUT_STATUS else 1


def _health_change(was: PlayerThen, now: PlayerThen) -> str | None:
    before, after = _severity(was.status), _severity(now.status)
    if before != after:
        if not before:
            return "newly_hurt"
        if not after:
            return "back"
        return "worse" if after > before else "better"
    if after < 2 or not (was.back and now.back):
        return None  # a doubtful player's date is only his next game, so it moves every day
    moved = dt.date.fromisoformat(now.back) - dt.date.fromisoformat(was.back)
    return "return_moved" if abs(moved.days) >= RETURN_MOVED_DAYS else None


def _roster_moves(then: Mapping[int, PlayerThen], now: Mapping[int, PlayerThen]) -> dict[str, list[str]]:
    return {
        "added": [p.name for i, p in now.items() if i not in then],
        "dropped": [p.name for i, p in then.items() if i not in now],
    }


# --------------------------------------------------------------------------- #
# What to do                                                                  #
# --------------------------------------------------------------------------- #


def _pickups(result: Mapping[str, Any]) -> dict[str, Any]:
    """The one pickup, or set of pickups, worth making, or why there is none."""
    moves, strategy = result["moves"], result["strategy"]
    kind = strategy["recommendation"]

    def answer(words: str, pairs: Sequence[tuple[str, str | None]] = ()) -> dict[str, Any]:
        return {
            "worth_it": bool(pairs),
            "in_words": words,
            "moves": [{"add": add, "drop": drop} for add, drop in pairs],
            "players": [name for pair in pairs for name in pair if name],
            "adds_left": moves["left_this_matchup"] if moves else None,
            "kind_of_week": kind,
        }

    if moves and moves["left_this_matchup"] == 0:
        return answer("No adds left, so no pickups today.")
    plan = strategy["plan"]
    if kind in ("push", "swing") and plan and plan["worth_making"]:
        pairs = [(m["add"], m["drop"]) for m in plan["moves"]]
        chance = f"{_pct(plan['win_chance_now'])} to {_pct(plan['win_chance_after'])} to win this matchup"
        return answer(f"{_swaps(pairs)}: {chance}{_together(pairs)}.", pairs)
    if stash := next((s for s in strategy["stashes"] if s["worth_a_move"]), None):
        pair = (stash["add"], stash["drop"])
        return answer(f"{_swaps([pair])}, for next week: {stash['in_words']['overall']}", [pair])
    listed = (*result["free_agents"], *result["on_waivers"]) if kind == "push" else ()
    if best := max(
        (p for p in listed if p["worth_a_move"]), key=lambda p: float(p["realistic_gain"]), default=None
    ):
        pair = (best["add"]["name"], best["drop"])
        waiver = best["add"].get("waivers")
        caveat = f" {waiver['caveat']}" if waiver else ""
        return answer(f"{_swaps([pair])}: {best['in_words']['overall']}{caveat}", [pair])
    return answer("No pickup would help enough to matter.")


def _swaps(pairs: Sequence[tuple[str, str | None]]) -> str:
    return "; ".join(f"Add {add}" + (f" and drop {drop}" if drop else "") for add, drop in pairs)


def _together(pairs: Sequence[tuple[str, str | None]]) -> str:
    return " if you make all of them" if len(pairs) > 1 else ""


# --------------------------------------------------------------------------- #
# Wording                                                                     #
# --------------------------------------------------------------------------- #

HEALTH_WORDS = {
    "newly_hurt": "newly hurt ({now})",
    "back": "healthy again",
    "worse": "worse, now {now}",
    "better": "better, now {now}",
    "return_moved": "new return date {earliest_return}",
}


def _news_in_words(then: Snapshot | None, changes: Mapping[str, Any] | None) -> str:
    if not then or not changes:
        return "This is your first brief, so changes will show from the next day on."
    since = f"{dt.date.fromisoformat(then.date):%b} {int(then.date[-2:])}"
    chance = changes["win_chance"]
    if chance is None:
        said = [f"New matchup since {since}."]
    elif abs(chance["change"]) < COIN_FLIP_GAP:
        said = [f"About the same as on {since}."]
    else:
        way = "Up" if chance["change"] > 0 else "Down"
        said = [f"{way} from {_pct(chance['was'])} on {since}."]
    for whose, side in (("Yours", "my_players"), ("Opponent's", "opponent_players")):
        if changes[side]:
            players = (f"{p['name']} {HEALTH_WORDS[p['change']].format(**p)}" for p in changes[side])
            said.append(f"{whose}: {'; '.join(players)}.")
    return " ".join(said)


def _to_do_in_words(to_do: Sequence[str]) -> str:
    return "Nothing to do today." if not to_do else f"To do today: {' '.join(to_do)}"


def _pct(share: float) -> str:
    return "over 99%" if share > 0.99 else "under 1%" if share < 0.01 else f"{share:.0%}"
