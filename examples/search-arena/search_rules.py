"""Team observations and order admission for Freight Exchange with optional limited sight."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import STANDARD, SquadTuning

type Json = dict[str, Any]


def distance(a: rules.Cell, b: rules.Cell) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def in_sight(
    origins: Sequence[rules.Cell],
    target: rules.Cell,
    size: int,
    sight: int | None,
    tuning: SquadTuning = STANDARD,
) -> bool:
    if sight is None:
        return True
    return any(
        distance(origin, target) <= sight
        and (
            not tuning.walls_block_sight
            or rules.first_blocker(origin, target, size=size, terrain=tuning.terrain) is None
        )
        for origin in origins
    )


def observe(
    state: rules.State, seat: rules.Team, sight: int | None, previous: Json | None = None
) -> Json:
    """Take one team's snapshot immediately before any orders for this round lock."""
    if seat not in rules.TEAMS:
        raise ValueError("Unknown squad seat")
    if sight is not None and (type(sight) is not int or not 1 <= sight <= 2 * (state.size - 1)):
        raise ValueError("Sight must be a positive cell distance within the board, or null")
    if state.winner is not None:
        raise ValueError("A finished game has no further planning turn")
    layout = rules.board(
        state.mirrored, size=state.size, round_limit=state.round_limit, tuning=state.tuning
    )
    board = {
        name: layout[name]
        for name in (
            "name",
            "size",
            "walls",
            "west",
            "east",
            "enemyRelays",
            "roundLimit",
            "scoreTarget",
        )
    }
    if "tuning" in layout:
        board["tuning"] = layout["tuning"]
    if previous is not None and (
        previous["seat"] != seat
        or previous["round"] + 1 != state.number
        or any(
            previous["board"].get(k) != board.get(k)
            for k in ("size", "roundLimit", "tuning", "enemyRelays")
        )
        or previous["sight"] != sight
    ):
        raise ValueError("Expected the preceding observation for this seat and ruleset")
    own: Json = {
        tank_id: {
            **tank.model_dump(mode="json"),
            **rules.stats_for(state, tank_id).model_dump(mode="json"),
        }
        for tank_id, tank in state.tanks.items()
        if rules.team_of(tank_id) == seat
    }
    observers = [state.tanks[tank_id].position for tank_id in own if state.tanks[tank_id].hull]
    contacts: Json = {}
    for tank_id, tank in state.tanks.items():
        if tank_id in own:
            continue
        last = previous["contacts"].get(tank_id) if previous else None
        if last and last["status"] == "destroyed":
            contacts[tank_id] = dict(last)
        elif in_sight(observers, tank.position, state.size, sight, state.tuning):
            contacts[tank_id] = {
                "status": "visible" if tank.hull else "destroyed",
                "position": list(tank.position),
                "seenRound": state.number,
                "hull": tank.hull,
                "loadout": tank.loadout,
            }
        elif last:
            contacts[tank_id] = {**last, "status": "lastSeen"}

    visible = {
        key: state.tanks[key].position for key, c in contacts.items() if c["status"] == "visible"
    }
    routes: Json = {}
    for tank_id, allied in own.items():
        if not allied["hull"]:
            continue
        gun = rules.weapon_for(state.tanks[tank_id].loadout, state.tuning)
        routes[tank_id] = [
            {
                "end": list(end),
                "path": [list(cell) for cell in path],
                "shotIfEnemyStays": [
                    enemy
                    for enemy, position in visible.items()
                    if len(path) * state.tuning.step_cost + allied["attack_cost"]
                    <= allied["pressure"]
                    and gun.reaches(distance(end, position))
                    and rules.shot_blocker(state, end, position) is None
                ],
            }
            for end, path in rules.reachable(state, tank_id).items()
        ]
    trails = previous["ownTrail"] if previous else {}
    loadouts: tuple[rules.Loadout, ...] = ("brawler", "sniper")
    return {
        "round": state.number,
        "seat": seat,
        "sight": sight,
        "board": board,
        "scores": dict(state.scores),
        "own": own,
        "ownTrail": {k: [*trails.get(k, ()), tank["position"]] for k, tank in own.items()},
        "contacts": contacts,
        "routes": routes,
        "weapons": {
            kind: rules.weapon_for(kind, state.tuning).model_dump(mode="json") for kind in loadouts
        },
    }


def legal_orders(observation: Json) -> dict[str, dict[str, rules.Order]]:
    """Build both the human and model menus from exactly the information the pilot gets."""
    visible = [
        tank_id
        for tank_id, contact in observation["contacts"].items()
        if contact["status"] == "visible"
    ]
    orders: dict[str, dict[str, rules.Order]] = {}
    for tank_id, routes in observation["routes"].items():
        tank = observation["own"][tank_id]
        menu: dict[str, rules.Order] = {}
        for route in routes:
            path = tuple((x, y) for x, y in route["path"])
            x, y = route["end"]
            prefix = f"{x},{y}"
            menu[f"{prefix} Hold"] = rules.Order(path=path, action="Hold")
            if (
                len(path) * observation["board"].get("tuning", {}).get("step_cost", 1)
                + tank["attack_cost"]
                <= tank["pressure"]
            ):
                for target in visible:
                    menu[f"{prefix} Attack {target}"] = rules.Order(
                        path=path, action="Attack", target=target
                    )
        orders[tank_id] = menu
    return orders


def select_orders(observation: Json, answer: Mapping[str, object]) -> dict[str, rules.Order]:
    menus = legal_orders(observation)
    if set(answer) != set(menus):
        raise ValueError("Choose one legal order for each living allied tank")
    orders = {}
    for tank, value in answer.items():
        if not isinstance(value, str) or value not in menus[tank]:
            raise ValueError(f"Unavailable order for {tank}")
        orders[tank] = menus[tank][value]
    return orders


def model_prompt(observation: Json, *, instruction: str | None = None) -> tuple[str, Json]:
    menus = legal_orders(observation)
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": list(menus),
        "properties": {
            tank: {"type": "string", "enum": list(choices)} for tank, choices in menus.items()
        },
    }
    message = (
        "Command your two-tank squad in the abstract board game Freight Exchange. "
        "Choose one legal destination and action per living tank. "
        "Cells are [x,y] from the top left. "
        "Both squads lock orders simultaneously, move, then fire. A wall or a distance outside "
        "the weapon band stops a hit. Each completed step costs one pressure; firing costs the "
        "tank's attack_cost. Regain three pressure next round up to six. "
        "Only visible living contacts can be named for an attack; a shot resolves against the "
        "target's position after movement. A numbered sight radius uses Manhattan distance "
        "and clear line of sight from either living ally at the start of the round. Null sight "
        "gives full visibility. LastSeen contacts report an earlier observation. "
        "Only the enemy relay awards a point each round, if occupied by surviving attackers and "
        "no defender. Win on elimination or the relay target. At the round limit, points and "
        "then remaining hull decide the winner. Use the board and your own judgment.\n"
    )
    if config := observation["board"].get("tuning"):
        message = (
            "Command your two-tank squad in Freight Exchange. Choose one legal order for each "
            "living tank. Both squads move then fire. Only visible contacts can be targeted. "
            "LastSeen is an earlier observation. Distances use horizontal and vertical steps. "
            + SquadTuning.model_validate(config).brief(observation["board"]["roundLimit"])
            + "\n"
        )
    if instruction is not None:
        message += f"Optional tactics instruction from your predecessor: {instruction}\n"
    return message + json.dumps(observation, separators=(",", ":")), schema
