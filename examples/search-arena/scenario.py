"""Run a Freight Exchange search game and export both teams' pre-lock views."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from typing import Any

from ruleset import SearchRuleset
from search_rules import observe, select_orders

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_experiment import Plan, _battle, _battle_board
from steel_onslaught.v2.transfer_runner import _digest

type Json = dict[str, Any]
type Chooser = Callable[[Json], dict[str, str]]
SEATS: tuple[rules.Team, ...] = ("red", "blue")


def initial_state(size: int, *, round_limit: int = rules.ROUND_LIMIT) -> rules.State:
    return SearchRuleset(size=size, round_limit=round_limit).initial_state()


def _distances(board: Json, goals: set[rules.Cell]) -> dict[rules.Cell, int]:
    """Distance through public terrain to the nearest goal, including around walls."""
    size = board["size"]
    walls = {(x, y) for x, y in board["walls"]}
    distance = dict.fromkeys(goals, 0)
    frontier = deque(goals)
    while frontier:
        x, y = frontier.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            cell = nx, ny
            if 0 <= nx < size and 0 <= ny < size and cell not in walls and cell not in distance:
                distance[cell] = distance[x, y] + 1
                frontier.append(cell)
    return distance


def choose(observation: Json) -> dict[str, str]:
    """Press the relay, engage spotted targets and briefly investigate lost contacts."""
    board = observation["board"]
    relay = {(x, y) for x, y in board[board["enemyRelays"][observation["seat"]]]}
    approach = _distances(board, relay)
    contacts = observation["contacts"]
    recent = {
        (c["position"][0], c["position"][1])
        for c in contacts.values()
        if c["status"] == "lastSeen" and observation["round"] - c["seenRound"] <= 2
    }
    pursuit = _distances(board, recent) if recent else {}
    occupied = {
        (unit["position"][0], unit["position"][1])
        for unit in observation["own"].values()
        if unit["hull"]
    } | {
        (c["position"][0], c["position"][1]) for c in contacts.values() if c["status"] == "visible"
    }

    selections: dict[str, str] = {}
    reserved: set[rules.Cell] = set()
    for tank_id, routes in observation["routes"].items():
        unit = observation["own"][tank_id]
        start = unit["position"][0], unit["position"][1]
        # The second pilot can investigate. The lead pilot keeps pressure on the relay.
        search = tank_id.endswith("-2") and start not in relay and 0 < pursuit.get(start, 0) <= 8
        distance = pursuit if search else approach
        best: tuple[bool, bool, bool, float, int, int] | None = None
        selected = start
        for route in routes:
            x, y = route["end"]
            end = x, y
            path = route["path"]
            shots = route["shotIfEnemyStays"]
            rank = (
                start in relay and end not in relay,
                end in reserved or any((px, py) in occupied for px, py in path),
                not bool(shots),
                distance.get(end, float("inf")),
                min((contacts[opponent]["hull"] for opponent in shots), default=0),
                len(path),
            )
            if best is None or rank < best:
                best = rank
                selected = end
                action = "Hold"
                if shots:
                    target = min(shots, key=lambda opponent: (contacts[opponent]["hull"], opponent))
                    action = f"Attack {target}"
                selections[tank_id] = f"{x},{y} {action}"
        reserved.add(selected)
    return selections


def _views(states: list[rules.State], sight: int | None) -> Json:
    views: Json = {}
    for team in SEATS:
        turns = []
        previous = None
        for state in states:
            previous = observe(state, team, sight, previous)
            turns.append(previous)
        views[team] = turns
    return views


def replay_case(
    match_id: str,
    sight: int | None,
    result: Json,
    *,
    pilots: dict[str, str],
    variant: str | None = None,
    profile: SearchRuleset | None = None,
) -> Json:
    """Package a completed canonical battle with the information available at each lock."""
    if result["id"] != match_id or result["winner"] is None or not result["rounds"]:
        raise ValueError("Expected a finished battle with the requested match ID")
    initial = rules.State.model_validate(result["initial"])
    if profile is None:
        profile = SearchRuleset.from_opening(initial, sight, result.get("rewindWindowRounds", 0))
    if profile.sight != sight or profile.initial_state() != initial:
        raise ValueError("Replay opening differs from its recorded ruleset.")
    states = [initial, *(rules.State.model_validate(row["state"]) for row in result["rounds"][:-1])]
    views = _views(states, sight)
    sensor_views = views if sight == 8 else _views(states, 8)
    if variant is None:
        scale = "small" if initial.size <= 24 else "large"
        visibility = "open" if sight is None else "search"
        variant = f"{scale}-{visibility}"
    result = {
        **result,
        "ruleset": profile.document(),
        "rulesetSha256": profile.fingerprint(),
        "pilots": pilots,
        "board": _battle_board(initial),
        "boardSize": initial.size,
        "sight": sight,
        "foundrySeat": "blue",
        "variant": variant,
    }
    return {
        "version": "search-arena-case.v1",
        "result": result,
        "resultSha256": _digest(result),
        "views": views,
        "viewsSha256": _digest(views),
        "sensorViews": sensor_views,
        "sensorViewsSha256": _digest(sensor_views),
    }


def _plan(seat: rules.Team, sight: int | None, chooser: Chooser) -> Plan:
    previous: Json | None = None

    def orders(state: rules.State, _completed: list[Json]) -> dict[str, rules.Order]:
        nonlocal previous
        previous = observe(state, seat, sight, previous)
        return select_orders(previous, chooser(previous))

    return orders


def run_demo(
    size: int = 48,
    sight: int | None = 8,
    *,
    round_limit: int = rules.ROUND_LIMIT,
    choose_order: Chooser = choose,
    pilot_name: str = "scripted",
    match_id: str = "search-demo",
    profile: SearchRuleset | None = None,
) -> Json:
    profile = profile or SearchRuleset(size=size, sight=sight, round_limit=round_limit)
    initial = profile.initial_state()
    sight = profile.sight
    plans = {seat: _plan(seat, sight, choose_order) for seat in SEATS}
    result = _battle(match_id, initial, plans, rewind_window=profile.rewind_window_rounds)
    return replay_case(
        match_id, sight, result, pilots={"red": pilot_name, "blue": pilot_name}, profile=profile
    )
