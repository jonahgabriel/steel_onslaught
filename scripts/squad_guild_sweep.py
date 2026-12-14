"""Run the deterministic guild matrix with normal squad order admission.

uv run python scripts/squad_guild_sweep.py --output-dir guild-results
Without an output directory, write the JSON report to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_experiment import Plan, _battle, _scripted

type Scenario = Literal["default", "relay_sprint", "close_brawlers", "repeat_snipers"]
type Guild = Literal["courier", "foundry"]
type Json = dict[str, Any]

SCENARIOS: tuple[Scenario, ...] = ("default", "relay_sprint", "close_brawlers", "repeat_snipers")
SIDES: tuple[rules.Team, ...] = ("red", "blue")
GUILDS: tuple[Guild, ...] = ("courier", "foundry")
TIERS = (-2, -1, 0, 1, 2)
SIZES = (20, 40)
HOLD = rules.Order(path=(), action="Hold")


def other(side: rules.Team) -> rules.Team:
    return "blue" if side == "red" else "red"


def rotate_for(side: rules.Team, cell: rules.Cell, size: int) -> rules.Cell:
    return rules.rotate(cell, size=size) if side == "blue" else cell


def opening(
    scenario: Scenario, size: int, side: rules.Team, guild: Guild, tier: int
) -> rules.State:
    overlay = rules.GuildOverlay(version="squad-guild.v1", guild=guild, tier=tier)
    state = rules.initial_state(size=size, guilds={side: overlay})
    if scenario == "default":
        return state

    tanks = dict(state.tanks)
    enemy = other(side)
    if scenario == "relay_sprint":
        # A five-step straight lane to the enemy pad, reproduced by rotation for its rival.
        goal_x, goal_y = min(rules.enemy_relay(state, "red-1"))
        runner = (goal_x - 5, goal_y)
        for seat in (side, enemy):
            for suffix, cell in (("1", runner), ("2", (0, 0))):
                tank_id = f"{seat}-{suffix}"
                tanks[tank_id] = tanks[tank_id].evolve(
                    update={"position": rotate_for(seat, cell, size)}
                )
    else:
        # Isolate the named pair in a clear lane. Its partners have already been eliminated.
        role = "1" if scenario == "close_brawlers" else "2"
        enemy_x = 6 if scenario == "close_brawlers" else 10
        for tank_id, tank in tanks.items():
            if not tank_id.endswith(role):
                tanks[tank_id] = tank.evolve(update={"hull": 0})
                continue
            loc = (4, 1) if rules.team_of(tank_id) == side else (enemy_x, 1)
            data: Json = {"position": rotate_for(side, loc, size)}
            if scenario == "repeat_snipers":
                data["pressure"] = 3
            tanks[tank_id] = tank.evolve(update=data)
    return state.evolve(update={"tanks": tanks})


def choose(scenario: Scenario, focal: rules.Team, seat: rules.Team) -> Plan:
    if scenario == "default":
        return _scripted(seat)

    def orders(state: rules.State, completed: list[Json]) -> dict[str, rules.Order]:
        result = {}
        for tank_id in state.living:
            team = rules.team_of(tank_id)
            if team != seat:
                continue
            tank = state.tanks[tank_id]
            if scenario == "relay_sprint":
                if tank.loadout != "brawler":
                    result[tank_id] = HOLD
                    continue
                # The runner stays in its starting lane and stops on the first opposing pad.
                pad = rules.enemy_relay(state, tank_id)
                dx = 1 if team == "red" else -1
                x, y = tank.position
                path: list[rules.Cell] = []
                budget = min(tank.pressure, rules.stats_for(state, tank_id).max_steps)
                while (x, y) not in pad and len(path) < budget:
                    x += dx
                    path.append((x, y))
                result[tank_id] = rules.Order(path=tuple(path), action="Hold")
                continue
            target = next(enemy for enemy in state.living if rules.team_of(enemy) != team)
            route: tuple[rules.Cell, ...] = ()
            cost = rules.stats_for(state, tank_id).attack_cost
            if scenario == "repeat_snipers" and tank.pressure >= cost + 1:
                # Sidestep between two clear firing positions whenever the shot is affordable.
                normal_x, normal_y = rotate_for(focal, tank.position, state.size)
                route = (rotate_for(focal, (normal_x, 3 - normal_y), state.size),)
            result[tank_id] = (
                rules.Order(path=route, action="Attack", target=target)
                if tank.pressure >= cost
                else HOLD
            )
        return result

    return orders


def run_case(scenario: Scenario, size: int, side: rules.Team, guild: Guild, tier: int) -> Json:
    match_id = f"{scenario}-{size}-{side}-{guild}-{tier:+d}"
    start = opening(scenario, size, side, guild, tier)
    plans = {seat: choose(scenario, side, seat) for seat in SIDES}
    battle = _battle(match_id, start, plans)
    state = start
    turns = []
    shots: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    damage: Counter[str] = Counter()
    first_point: dict[str, int] = {}
    first_hit: dict[str, int] = {}
    accepted = 0
    for record in battle["rounds"]:
        accepted += len(record["orders"])
        next_state = rules.State.model_validate(record["state"])
        for e in record["events"]:
            if e["kind"] == "shot":
                shooter_side = rules.team_of(e["tank_id"])
                shots[shooter_side] += 1
                if e["reason"] == "hit":
                    hits[shooter_side] += 1
                    first_hit.setdefault(shooter_side, state.number)
            if e["kind"] == "score":
                first_point.setdefault(e["team"], state.number)
        for tank_id in state.living:
            attacker = other(rules.team_of(tank_id))
            damage[attacker] += state.tanks[tank_id].hull - next_state.tanks[tank_id].hull
        turns.append({"round": state.number, "orders": record["orders"]})
        state = next_state
    return {
        "id": match_id,
        "scenario": scenario,
        "size": size,
        "focal": side,
        "guild": guild,
        "tier": tier,
        "initial": start.model_dump(mode="json"),
        "orders": turns,
        "accepted": accepted,
        "rounds": len(turns),
        "shots": dict(shots),
        "hits": dict(hits),
        "hullDamageDealt": dict(damage),
        "firstHit": first_hit,
        "firstPoint": first_point,
        "points": dict(state.scores),
        "finalHull": {tank_id: tank.hull for tank_id, tank in state.tanks.items()},
        "winner": state.winner,
        "reason": state.reason,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="write guild-sweep.json here")
    args = parser.parse_args()
    cases = [
        run_case(scenario, size, side, guild, tier)
        for scenario in SCENARIOS
        for size in SIZES
        for side in SIDES
        for guild in GUILDS
        for tier in TIERS
    ]
    report = {
        "version": "squad-guild-sweep.v1",
        "rules": rules.RULES_VERSION,
        "method": (
            "One mixed squad per side. Only the focal side receives the named guild. "
            "Paired deterministic role and seat checks use identical policies, no random seed, "
            "and no model calls. The default policy runs the ordinary match. In the sprint, "
            "both Brawlers aim at the enemy pad from five steps away while Snipers hold. "
            "The duels start with a single living Brawler or Sniper on both sides. "
            "Brawlers hold position and shoot at range two. Snipers start at range six with "
            "three pressure and prefer an affordable one-cell sidestep before attacking."
        ),
        "cases": cases,
    }
    if args.output_dir is None:
        json.dump(report, sys.stdout, separators=(",", ":"))
        print()
    else:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        destination = args.output_dir / "guild-sweep.json"
        destination.write_text(json.dumps(report, separators=(",", ":")) + "\n", encoding="utf-8")
        print(destination)


if __name__ == "__main__":
    main()
