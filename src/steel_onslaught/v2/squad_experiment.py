"""Paired Freight Exchange trials with frozen public examples at equipment or planning time."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Literal

from steel_onslaught.match.composition import build_event_factory
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.pilots import LUNA_MODEL, PilotError, request_luna_json
from steel_onslaught.v2.squad_tuning import STANDARD, SquadTuning
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow

type Json = dict[str, Any]
type Mode = Literal["scripted", "luna"]
type Orders = dict[str, rules.Order]
type Plan = Callable[[rules.State, list[Json]], Orders]
type Requester = Callable[[str, dict[str, object]], str]
CONDITIONS: Final = ("baseline", "loadout", "planning", "both")
LEGACY_VERSION: Final = "squad-experiment.v1"
VERSION: Final = "squad-experiment.v2"
HISTORY_GRID_SIZE: Final = 20


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _distance(a: rules.Cell, b: rules.Cell) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _ids(seat: rules.Team) -> tuple[str, ...]:
    return tuple(tank_id for tank_id in rules.TANK_IDS if rules.team_of(tank_id) == seat)


def _other(seat: rules.Team) -> rules.Team:
    return "blue" if seat == "red" else "red"


def _scripted(seat: rules.Team) -> Plan:
    def choose(state: rules.State, completed: list[Json]) -> Orders:
        orders: Orders = {}
        enemies = [k for k in state.living if rules.team_of(k) != seat]
        reserved: set[rules.Cell] = set()
        for tank_id in (k for k in state.living if rules.team_of(k) == seat):
            best = rules.Order(path=(), action="Hold")
            unit = state.tanks[tank_id]
            gun = rules.weapon_for(unit.loadout, state.tuning)
            attack_cost = rules.stats_for(state, tank_id).attack_cost
            relay = rules.enemy_relay(state, tank_id)
            high = float("-inf")
            occupied = {state.tanks[k].position for k in state.living if k != tank_id}
            for end, path in rules.reachable(state, tank_id).items():
                score = -3 * min(_distance(end, goal) for goal in relay) - len(path) * 0.15
                if end in relay:
                    score += 6
                if end in reserved or any(cell in occupied for cell in path):
                    score -= 12
                order = rules.Order(path=path, action="Hold")
                if len(path) * state.tuning.step_cost + attack_cost <= unit.pressure:
                    targets = [
                        k
                        for k in enemies
                        if gun.reaches(_distance(end, state.tanks[k].position))
                        and rules.shot_blocker(state, end, state.tanks[k].position) is None
                    ]
                    if targets:
                        target = min(targets, key=lambda k: state.tanks[k].hull)
                        order = rules.Order(path=path, action="Attack", target=target)
                        score += 6 if state.tanks[target].hull > gun.damage else 15
                if score > high:
                    high, best = score, order
            reserved.add(best.path[-1] if best.path else unit.position)
            orders[tank_id] = best
        return orders

    return choose


def _ask_model(prompt: str, schema: dict[str, object], codex_home: Path | None) -> Json:
    return _parse_choices(request_luna_json(prompt, schema, codex_home))


def _parse_choices(response: str) -> Json:
    try:
        answers = json.loads(response)
    except ValueError:
        raise PilotError("The model returned malformed squad choices. Retry the trial.") from None
    if not isinstance(answers, dict):
        raise PilotError("The model returned malformed squad choices. Retry the trial.")
    return answers


def _select(
    observation: Json,
    allowed: Mapping[str, Sequence[str]],
    codex_home: Path | None,
    *,
    requester: Requester | None = None,
    context_text: str = "",
) -> dict[str, str]:
    schema: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "required": list(allowed),
        "properties": {
            tank: {"type": "string", "enum": list(labels)} for tank, labels in allowed.items()
        },
    }
    tuning = SquadTuning.model_validate(observation["board"].get("tuning", {}))
    shot_cost = (
        "Use each tank's tankStats: max_steps is its route limit, max_hull is its starting hull, "
        "and attack_cost is the pressure to fire in addition to movement. "
        "The board's baseMaxSteps gives the neutral route limit."
        if "tankStats" in observation
        else f"Attack costs {tuning.attack_cost} pressure plus movement."
    )
    examples = (
        "The prior_games block contains public facts from earlier games on separate "
        "starting boards. "
        "Each source seat identifies the side that made those choices. Read its coordinates "
        "using that source's grid size and orientation. "
        if context_text
        else "Example battles, when supplied, are prior public observations by this side. "
        "Their coordinates use historyGridSize. "
    )
    prior = f"<prior_games>\n{context_text}\n</prior_games>\n" if context_text else ""
    cap = observation["board"]["roundLimit"]
    # Preserve the instructions used to collect the existing neutral prompt corpus.
    combat_rules = (
        "A wall or a distance outside a weapon's band stops a hit. "
        f"{shot_cost} Each completed step costs 1; gain 3 pressure next round, up to 6. "
        "Score one point per round by holding the enemy relay without a defending tank, "
        f"regardless of allied tank count. First to 3, elimination, or after round {cap} "
        "points then hull decide the winner."
        if tuning == STANDARD
        else f"{shot_cost} {tuning.brief(cap)}"
    )
    prompt = (
        "Command your team in the abstract board game Freight Exchange. "
        "Choose one legal option for each named tank. Coordinates [x,y] count from the top left. "
        f"Tanks move simultaneously then fire at named enemies. {combat_rules} "
        "At loadout time choose each weapon; at planning time choose a destination and action. "
        f"{examples}The current map uses board.size. "
        "Use the current map and your own judgment. Return only the requested selections.\n"
        + prior
        + json.dumps(observation, separators=(",", ":"))
    )
    answers = (
        _ask_model(prompt, schema, codex_home)
        if requester is None
        else _parse_choices(requester(prompt, schema))
    )
    if answers.keys() != allowed.keys() or any(
        not isinstance(answers[k], str) or answers[k] not in allowed[k] for k in allowed
    ):
        raise PilotError("The model returned an unavailable squad choice. Retry the trial.")
    return {k: str(answers[k]) for k in allowed}


def _weapon_info(tuning: SquadTuning = STANDARD) -> Json:
    loadouts: tuple[rules.Loadout, ...] = ("brawler", "sniper")
    return {k: rules.weapon_for(k, tuning).model_dump(mode="json") for k in loadouts}


def _outcome(winner: str, seat: rules.Team) -> str:
    return "draw" if winner == "draw" else ("win" if winner == seat else "loss")


def _public_turn(before: rules.State, resolved: Json, seat: rules.Team) -> Json:
    after = resolved["state"]
    tanks = {}
    shots = {e["tank_id"]: e["reason"] for e in resolved["events"] if e["kind"] == "shot"}
    for tank in _ids(seat):
        if tank not in resolved["orders"]:
            continue
        order = resolved["orders"][tank]
        tanks[tank] = {
            "from": list(before.tanks[tank].position),
            "end": after["tanks"][tank]["position"],
            "action": order["action"],
            "target": order["target"],
            "shot": shots.get(tank),
            "hull": after["tanks"][tank]["hull"],
        }
    return {"round": resolved["number"], "tanks": tanks, "scores": after["scores"]}


def _luna_plan(
    seat: rules.Team,
    history: list[Json],
    codex_home: Path | None,
    selection_grid_size: int,
    *,
    requester: Requester | None = None,
    context_text: str = "",
    strategy_prompt: str | None = None,
) -> Plan:
    def choose(state: rules.State, completed: list[Json]) -> Orders:
        choices: dict[str, dict[str, rules.Order]] = {}
        routes: dict[str, list[Json]] = {}
        enemies = [k for k in state.living if rules.team_of(k) != seat]
        for tank_id in (k for k in state.living if rules.team_of(k) == seat):
            unit = state.tanks[tank_id]
            gun = rules.weapon_for(unit.loadout, state.tuning)
            attack_cost = rules.stats_for(state, tank_id).attack_cost
            menu: dict[str, rules.Order] = {}
            routes[tank_id] = []
            for end, path in rules.reachable(state, tank_id).items():
                prefix = f"{end[0]},{end[1]}"
                menu[f"{prefix} Hold"] = rules.Order(path=path, action="Hold")
                if len(path) * state.tuning.step_cost + attack_cost <= unit.pressure:
                    for enemy in enemies:
                        menu[f"{prefix} Attack {enemy}"] = rules.Order(
                            path=path, action="Attack", target=enemy
                        )
                routes[tank_id].append(
                    {
                        "end": end,
                        "path": path,
                        "shotIfEnemyStays": [
                            enemy
                            for enemy in enemies
                            if gun.reaches(_distance(end, state.tanks[enemy].position))
                            and rules.shot_blocker(state, end, state.tanks[enemy].position) is None
                        ],
                    }
                )
            choices[tank_id] = menu
        observation = {
            "phase": "planning",
            "seat": seat,
            **({"strategyPrompt": strategy_prompt} if strategy_prompt is not None else {}),
            "round": state.number,
            "state": state.model_dump(mode="json"),
            **({"tankStats": _tank_stats(state)} if state.guilds else {}),
            "board": _battle_board(state),
            "historyGridSize": HISTORY_GRID_SIZE if history else None,
            "selectionGridSize": selection_grid_size,
            "weapons": _weapon_info(state.tuning),
            "routes": routes,
            "history": history,
            "currentMatchCompletedRounds": completed,
        }
        selections = _select(
            observation,
            {k: list(v) for k, v in choices.items()},
            codex_home,
            requester=requester,
            context_text=context_text,
        )
        return {k: choices[k][label] for k, label in selections.items()}

    return choose


def _battle(
    match_id: str, initial: rules.State, plans: Mapping[rules.Team, Plan], *, rewind_window: int = 0
) -> Json:
    workflow = SquadWorkflow.create(match_id, initial, rewind_window_rounds=rewind_window)
    prior: dict[rules.Team, list[Json]] = {"red": [], "blue": []}
    view = workflow.view()
    while view["status"] == "playing":
        state = rules.State.model_validate(view["current"])
        # Both sides plan against this same pre-lock snapshot. No readiness or command
        # receipts are part of a pilot's input, even when its decision is obtained second.
        orders: Orders = {}
        for team in rules.TEAMS:
            seat: rules.Team = "red" if team == "red" else "blue"
            theirs = plans[seat](state, prior[seat])
            if set(theirs) != {k for k in state.living if rules.team_of(k) == seat}:
                raise ValueError("Each side must return one order for every living allied tank.")
            orders.update(theirs)
        for tank_id in state.living:
            rules.validate_order(state, tank_id, orders[tank_id])
            receipt = workflow.submit(
                OrderCommand(
                    match_id=match_id,
                    round=state.number,
                    tank_id=tank_id,
                    command_id=f"{match_id}-{state.number}-{tank_id}",
                    observation_id=view["observation_id"],
                    order=orders[tank_id],
                )
            )
            if receipt.status != "accepted":
                raise ValueError(f"Squad order was rejected: {receipt.reason}")
        view = workflow.view()
        latest = view["rounds"][-1]
        for side in prior:
            prior[side].append(_public_turn(state, latest, side))
    final = rules.State.model_validate(view["current"])
    if final.winner is None:
        raise ValueError("The squad workflow ended without a winner or draw.")
    return {
        "id": match_id,
        "initial": initial.model_dump(mode="json"),
        "mirrored": initial.mirrored,
        "gridSize": initial.size,
        "loadouts": {k: t.loadout for k, t in initial.tanks.items()},
        "rounds": view["rounds"],
        "winner": final.winner,
        "reason": final.reason,
    }


def _tank_stats(state: rules.State) -> Json:
    return {tank: rules.stats_for(state, tank).model_dump(mode="json") for tank in rules.TANK_IDS}


def _battle_board(state: rules.State) -> Json:
    board = rules.board(
        state.mirrored, size=state.size, round_limit=state.round_limit, tuning=state.tuning
    )
    if state.guilds:
        board["baseMaxSteps"] = board.pop("maxSteps")
    return board


def _guild_state(
    size: int, mirrored: bool, red: rules.GuildOverlay | None, blue: rules.GuildOverlay | None
) -> rules.State:
    guilds = {
        side: overlay for side, overlay in (("red", red), ("blue", blue)) if overlay is not None
    }
    return rules.initial_state(size=size, mirrored=mirrored, guilds=guilds)


def guild_snapshot(red: rules.GuildOverlay | None, blue: rules.GuildOverlay | None) -> Json:
    """Record the selected documents, including an explicitly selected zero tier."""
    return {
        side: overlay.model_dump(mode="json") if overlay is not None else None
        for side, overlay in (("red", red), ("blue", blue))
    }


def scripted_grid_battle(
    size: int,
    *,
    red_guild: rules.GuildOverlay | None = None,
    blue_guild: rules.GuildOverlay | None = None,
) -> Json:
    """Run one mixed-weapon match for the local board viewer."""
    initial = _guild_state(size, False, red_guild, blue_guild)
    match_id = f"scripted-grid-{size}"
    metadata = {}
    if initial.guilds:
        metadata = {
            "guilds": guild_snapshot(red_guild, blue_guild),
            "effectiveStats": _tank_stats(initial),
        }
        match_id += "-" + _digest(metadata["guilds"])[:12]
    battle = _battle(match_id, initial, {"red": _scripted("red"), "blue": _scripted("blue")})
    return {**battle, "board": _battle_board(initial), **metadata}


def run_guild_trial(
    *,
    pilot: Mode = "scripted",
    grid_size: int = rules.SIZE,
    mirrored: bool = False,
    red_guild: rules.GuildOverlay | None = None,
    blue_guild: rules.GuildOverlay | None = None,
    codex_home: Path | None = None,
) -> Json:
    """Run a fresh mixed-weapon squad match from immutable, validated guild selections."""
    if pilot not in ("scripted", "luna"):
        raise ValueError("Guild trial pilot must be scripted or luna.")
    initial = _guild_state(grid_size, mirrored, red_guild, blue_guild)
    plans: dict[rules.Team, Plan] = {}
    for seat in ("red", "blue"):
        team: rules.Team = "red" if seat == "red" else "blue"
        plans[team] = (
            _luna_plan(team, [], codex_home, grid_size) if pilot == "luna" else _scripted(team)
        )
    battle = _battle(build_event_factory().identities.new_match_id(), initial, plans)
    return {
        **battle,
        "version": "squad-guild-trial.v1",
        "rulesVersion": rules.RULES_VERSION,
        "status": "complete",
        "pilot": pilot,
        "pilots": {k: LUNA_MODEL if pilot == "luna" else "scripted" for k in rules.TEAMS},
        "guilds": guild_snapshot(red_guild, blue_guild),
        "effectiveStats": _tank_stats(initial),
        "board": _battle_board(initial),
    }


def _practice() -> dict[rules.Team, list[Json]]:
    histories: dict[rules.Team, list[Json]] = {"red": [], "blue": []}
    for index, brawler_side in enumerate(("red", "blue"), 1):
        match_id = f"practice-{index}"
        # Both teams run the same active policy; swap fixed weapon rosters on the rotated board.
        loadouts: dict[str, rules.Loadout] = {
            k: "brawler" if rules.team_of(k) == brawler_side else "sniper" for k in rules.TANK_IDS
        }
        initial = rules.initial_state(loadouts, mirrored=True, size=HISTORY_GRID_SIZE)
        battle = _battle(match_id, initial, {"red": _scripted("red"), "blue": _scripted("blue")})
        for seat, history in histories.items():
            turns = []
            previous = initial
            for row in battle["rounds"]:
                turns.append(_public_turn(previous, row, seat))
                previous = rules.State.model_validate(row["state"])
            history.append(
                {
                    "id": match_id,
                    "seat": seat,
                    "outcome": _outcome(battle["winner"], seat),
                    "reason": battle["reason"],
                    "mirrored": True,
                    "enemyRelay": rules.board(True, size=HISTORY_GRID_SIZE)["enemyRelays"],
                    "roster": battle["loadouts"],
                    "rounds": turns,
                }
            )
    if any(
        {item["outcome"] for item in entries} != {"win", "loss"} for entries in histories.values()
    ):
        raise ValueError(
            "Fixed practice fixtures must demonstrate a completed win and a loss for both teams."
        )
    return histories


def _loadout_profile(raw: object, seat: rules.Team) -> dict[str, rules.Loadout]:
    if not isinstance(raw, dict) or set(raw) != set(_ids(seat)):
        raise ValueError(f"Expected one weapon selection for each {seat} tank.")
    result: dict[str, rules.Loadout] = {}
    for tank, weapon in raw.items():
        if weapon not in ("brawler", "sniper"):
            raise ValueError("Unknown squad weapon selection.")
        result[tank] = weapon
    return result


def _choose_weapons(
    pilot: Mode, seat: rules.Team, history: list[Json], codex_home: Path | None, grid_size: int
) -> dict[str, rules.Loadout]:
    initial = rules.initial_state(size=grid_size)
    if pilot == "scripted":
        return _loadout_profile({k: initial.tanks[k].loadout for k in _ids(seat)}, seat)
    observation = {
        "phase": "loadout",
        "seat": seat,
        "board": rules.board(size=grid_size),
        "historyGridSize": HISTORY_GRID_SIZE if history else None,
        "weapons": _weapon_info(),
        "opponentLoadouts": {k: initial.tanks[k].loadout for k in _ids(_other(seat))},
        "history": history,
    }
    return _loadout_profile(
        _select(observation, {k: ["brawler", "sniper"] for k in _ids(seat)}, codex_home), seat
    )


def _comparisons(trials: list[Json]) -> list[Json]:
    by_pair = {(row["seat"], row["condition"]): row for row in trials}
    pairs = []
    for seat in ("red", "blue"):
        for control, treatment in (
            ("baseline", "loadout"),
            ("baseline", "planning"),
            ("loadout", "both"),
            ("planning", "both"),
        ):
            if (seat, control) not in by_pair or (seat, treatment) not in by_pair:
                continue
            left, right = by_pair[seat, control], by_pair[seat, treatment]
            focal = [k for k in rules.TANK_IDS if rules.team_of(k) == seat]
            changed = [k for k in focal if left["loadouts"][k] != right["loadouts"][k]]
            first_difference = next(
                (
                    a["number"]
                    for a, b in zip(left["rounds"], right["rounds"], strict=False)
                    if any(a["orders"].get(k) != b["orders"].get(k) for k in focal)
                ),
                None,
            )
            pairs.append(
                {
                    "seat": seat,
                    "control": control,
                    "treatment": treatment,
                    "changedLoadouts": changed,
                    "firstDifferentOrderRound": first_difference,
                    "outcomes": [left["outcome"], right["outcome"]],
                }
            )
    return pairs


def _selection_context_digest(report: Json) -> str:
    # Bind geometry to existing selections while retaining the original roster-only checksum.
    return _digest(
        {
            key: report[key]
            for key in (
                "version",
                "rulesVersion",
                "pilot",
                "model",
                "historyDigest",
                "selectionDigest",
                "gridSize",
                "selectionGridSize",
                "historyGridSize",
            )
        }
    )


def _frozen_grid_sizes(frozen: Json) -> tuple[int, int]:
    metadata = {"gridSize", "selectionGridSize", "historyGridSize", "selectionContextDigest"}
    if frozen["version"] == LEGACY_VERSION:
        # The first published format only ran 20-cell boards and stored no grid metadata.
        if (metadata | {"reusedFromGridSize"}).intersection(frozen):
            raise ValueError("A legacy frozen report cannot declare grid metadata.")
        return HISTORY_GRID_SIZE, HISTORY_GRID_SIZE
    if not metadata.issubset(frozen) or frozen[
        "selectionContextDigest"
    ] != _selection_context_digest(frozen):
        raise ValueError("Frozen loadout report has missing or inconsistent grid metadata.")
    for key in ("gridSize", "selectionGridSize", "historyGridSize"):
        rules.validate_grid_size(frozen[key])
    if frozen["historyGridSize"] != HISTORY_GRID_SIZE:
        raise ValueError("Frozen report uses a different practice grid.")
    return frozen["gridSize"], frozen["selectionGridSize"]


def run_experiment(
    *,
    pilot: Mode = "scripted",
    seats: Sequence[rules.Team] = ("red", "blue"),
    conditions: Sequence[str] = CONDITIONS,
    selection_only: bool = False,
    reuse_loadouts: Json | None = None,
    grid_size: int = rules.SIZE,
    allow_cross_grid_loadouts: bool = False,
    codex_home: Path | None = None,
    checkpoint: Callable[[Json], None] | None = None,
) -> Json:
    rules.validate_grid_size(grid_size)
    if allow_cross_grid_loadouts and reuse_loadouts is None:
        raise ValueError("Cross-grid loadout reuse requires a frozen loadout report.")
    if (
        pilot not in ("scripted", "luna")
        or not seats
        or not conditions
        or (
            set(seats) - {"red", "blue"}
            or set(conditions) - set(CONDITIONS)
            or len(set(seats)) != len(seats)
            or len(set(conditions)) != len(conditions)
        )
    ):
        raise ValueError("Invalid or duplicate study pilot, seats, or conditions.")
    history = _practice()
    digest = _digest(history)
    report: Json = {
        "version": VERSION,
        "rulesVersion": rules.RULES_VERSION,
        "gridSize": grid_size,
        "historyGridSize": HISTORY_GRID_SIZE,
        "selectionGridSize": grid_size,
        "pilot": pilot,
        "model": LUNA_MODEL if pilot == "luna" else None,
        "status": "in-progress",
        "requestedSeats": list(seats),
        "requestedConditions": list(conditions),
        "history": history,
        "historyDigest": digest,
        "selections": {},
        "trials": [],
        "comparisons": [],
        "method": (
            "Two scripted practice matches on the rotated 20x20 board swap weapon pairs. "
            "Each side sees only its own examples. Held-out trials keep the board fixed, swap "
            "the focal seat and use one deterministic opponent. Weapon choices are frozen before "
            "planning. Scripted mode ignores history. Single Luna trials are exploratory."
        ),
    }
    reused = None
    if reuse_loadouts is not None:
        if (
            not isinstance(reuse_loadouts, dict)
            or reuse_loadouts.get("version") not in (LEGACY_VERSION, VERSION)
            or any(
                reuse_loadouts.get(k) != report[k]
                for k in ("rulesVersion", "pilot", "model", "historyDigest")
            )
            or _digest(reuse_loadouts.get("history")) != digest
            or not isinstance(reuse_loadouts.get("selections"), dict)
            or reuse_loadouts.get("selectionDigest") != _digest(reuse_loadouts.get("selections"))
        ):
            raise ValueError("Frozen loadout report does not match this study, pilot, and history.")
        previous_size, selection_size = _frozen_grid_sizes(reuse_loadouts)
        if not allow_cross_grid_loadouts and (
            previous_size != grid_size or selection_size != grid_size
        ):
            raise ValueError(
                "Frozen loadouts use a different grid; enable explicit cross-grid reuse."
            )
        report["selectionGridSize"] = selection_size
        report["reusedFromGridSize"] = previous_size
        reused = reuse_loadouts["selections"]
    for seat in seats:
        choices: dict[str, dict[str, rules.Loadout]] = {}
        report["selections"][seat] = choices
        for name, relevant in (
            ("blind", {"baseline", "planning"}),
            ("informed", {"loadout", "both"}),
        ):
            if not set(conditions) & relevant:
                continue
            report["active"] = {"phase": "loadout", "seat": seat, "profile": name}
            if checkpoint:
                checkpoint(report)
            if reused is not None:
                profiles = reused.get(seat)
                if not isinstance(profiles, dict) or name not in profiles:
                    raise ValueError(f"Frozen report is missing the {seat} {name} loadout.")
                choices[name] = _loadout_profile(profiles[name], seat)
            else:
                choices[name] = _choose_weapons(
                    pilot, seat, history[seat] if name == "informed" else [], codex_home, grid_size
                )
            report["selectionDigest"] = _digest(report["selections"])
            report["selectionContextDigest"] = _selection_context_digest(report)
            if checkpoint:
                checkpoint(report)
    for seat in () if selection_only else seats:
        choices = report["selections"][seat]
        for condition in conditions:
            report["active"] = {"phase": "planning", "seat": seat, "condition": condition}
            if checkpoint:
                checkpoint(report)
            equipment = choices["informed" if condition in ("loadout", "both") else "blind"]
            examples = history[seat] if condition in ("planning", "both") else []
            opponent = _other(seat)
            focal = (
                _luna_plan(seat, examples, codex_home, report["selectionGridSize"])
                if pilot == "luna"
                else _scripted(seat)
            )
            battle = _battle(
                f"trial-{seat}-{condition}",
                rules.initial_state(equipment, size=grid_size),
                {opponent: _scripted(opponent), seat: focal},
            )
            report["trials"].append(
                {
                    **battle,
                    "seat": seat,
                    "condition": condition,
                    "outcome": _outcome(battle["winner"], seat),
                }
            )
            report["comparisons"] = _comparisons(report["trials"])
            if checkpoint:
                checkpoint(report)
    report.pop("active", None)
    report["status"] = "complete"
    return report
