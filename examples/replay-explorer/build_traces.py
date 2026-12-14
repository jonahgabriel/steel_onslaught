"""Export replayable public process graphs from completed squad transfer cases.

Run inside the pinned steel_onslaught environment with uv run --frozen python.
The only runtime inputs are the verified case file and the local game engine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_experiment import _battle_board
from steel_onslaught.v2.squad_workflow import OrderCommand, SquadWorkflow
from steel_onslaught.v2.squad_workflow.models import Journal, OrderLocked, RoundResolved
from steel_onslaught.v2.transfer_context import QUESTION_CATALOG

type Json = dict[str, Any]

ARCHIVE = "Recorded in the match archive."
REPLAY = "Reconstructed by replaying the archived orders through SquadWorkflow."
RECEIPT = "Recorded by the planning requester during the match."
EMPTY_SHA = hashlib.sha256(b"").hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def compact(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, Json] = {}
        self.edges: list[Json] = []

    def node(
        self, key: str, kind: str, number: int, label: str, source: str, detail: Json, **fields: Any
    ) -> str:
        require(key not in self.nodes, f"Duplicate trace node {key}")
        self.nodes[key] = dict(
            id=key, kind=kind, round=number, label=label, source=source, detail=detail, **fields
        )
        return key

    def edge(self, start: str, end: str, kind: str, label: str) -> None:
        require(start in self.nodes and end in self.nodes, f"Unresolved edge {start} → {end}")
        self.edges.append({"from": start, "to": end, "kind": kind, "label": label})


def replay(case: Json) -> tuple[Journal, dict[str, Json]]:
    initial = rules.State.model_validate(case["initial"])
    require(
        compact(case["board"]) == compact(_battle_board(initial)),
        "Recorded board differs from the referee board",
    )
    match_id = case["id"]
    workflow = SquadWorkflow.create(match_id, initial)
    receipts = {}
    view = workflow.view()
    for row in case["rounds"]:
        state = rules.State.model_validate(view["current"])
        require(state.number == row["number"] and not state.winner, "Unexpected round number")
        require(set(state.living) == set(row["orders"]), "Orders differ from living tanks")
        for tank in state.living:
            command = OrderCommand(
                match_id=match_id,
                round=state.number,
                tank_id=tank,
                command_id=f"{match_id}-{state.number}-{tank}",
                observation_id=view["observation_id"],
                order=rules.Order.model_validate(row["orders"][tank]),
            )
            receipt = workflow.submit(command)
            require(
                receipt.status == "accepted" and receipt.receipt_id is not None, "Order rejected"
            )
            receipts[command.command_id] = receipt.model_dump(mode="json")
        view = workflow.view()
        require(
            compact(view["rounds"][-1]) == compact(row), f"Replay mismatch in round {state.number}"
        )
    final = view["current"]
    require(
        final["winner"] is not None
        and (final["winner"], final["reason"]) == (case["winner"], case["reason"]),
        "Terminal result differs from the archive",
    )
    return Journal.model_validate_json(workflow.dump_journal()), receipts


def setup(graph: Graph, case: Json) -> None:
    seats = case["seats"]
    briefing, context = case["briefing"], case["context"]
    receiver = briefing["seat"]
    require(set(seats) == set(rules.TEAMS) and receiver in seats, "Missing seat")
    require(seats[receiver]["role"] == "receiver", "Briefing seat differs from receiver")
    require(briefing["model"] == seats[receiver]["model"], "Briefing model differs from receiver")
    questions = briefing["mode"] == "questions"
    require(briefing["mode"] in ("none", "questions"), "Unknown briefing mode")
    content = context["text"].encode()
    require(
        context["bytes"] == len(content)
        and context["sha256"] == hashlib.sha256(content).hexdigest(),
        "Prior context digest differs from the archive",
    )
    excerpts = context["excerpts"]
    require(
        content == b"\n".join(compact(item) for item in excerpts)
        and context["source_ids"] == list(dict.fromkeys(item["source"] for item in excerpts))
        and context["answered_questions"]
        == list(dict.fromkeys(item["question"] for item in excerpts if "question" in item)),
        "Context excerpts differ from the referenced public inputs",
    )
    graph.node(
        "setup",
        "setup",
        0,
        "Match setup",
        ARCHIVE,
        {
            "caseId": case["id"],
            "board": case["board"],
            "initialState": case["initial"],
            "pilots": case["pilots"],
            "evaluation": case["evaluation"],
            "arm": case["arm"],
        },
    )
    for side in rules.TEAMS:
        seat = seats[side]
        require(case["pilots"][side] == seat["model"], "Pilot model differs from seat")
        scripted = seat["kind"] == "scripted"
        count = 0 if scripted else len(case["rounds"])
        extra = int(not scripted and questions and side == receiver)
        require(
            len(seat["planningReceipts"]) == count and seat["modelPromptCalls"] == count + extra,
            f"{side} planning receipt count differs from its call count",
        )
        expected = context["sha256"] if side == receiver and not scripted else EMPTY_SHA
        require(seat["contextSha256"] == expected, f"{side} has an unexpected prior context digest")
        for number, receipt in enumerate(seat["planningReceipts"], 1):
            require(
                receipt["round"] == number
                and receipt["contextSha256"] == expected
                and receipt["contextBytes"] == (len(content) if side == receiver else 0),
                f"{side} planning receipt differs from its input in round {number}",
            )
    selected = briefing["selected"]
    offered = briefing["offered"]
    require(
        len(set(selected)) == len(selected)
        and set(selected) <= set(offered)
        and selected == context["questions"],
        "Briefing selection differs from context request",
    )
    require(questions or not (selected or offered), "Unexpected questions without a briefing")
    if questions:
        graph.node(
            "briefing",
            "briefing",
            0,
            "Briefing questions offered",
            ARCHIVE,
            {
                "team": receiver,
                "model": briefing["model"],
                "questions": {q: QUESTION_CATALOG[q] for q in offered},
            },
            team=receiver,
        )
        graph.edge("setup", "briefing", "input", "Initial board and question menu")
        graph.node(
            "questions",
            "briefing",
            0,
            "Selected " + (", ".join(selected) or "no questions"),
            ARCHIVE,
            {"selected": selected, "model": briefing["model"], "provider": seats[receiver]["kind"]},
            team=receiver,
        )
        graph.edge("briefing", "questions", "output", "Recorded selection")
    if content or questions:
        graph.node(
            "context",
            "context",
            0,
            f"Prior history · {len(content):,} bytes",
            ARCHIVE,
            {k: v for k, v in context.items() if k != "text"},
            team=receiver,
        )
        graph.edge(
            "questions" if questions else "setup",
            "context",
            "output",
            "Public prior-game excerpts assembled",
        )


def event_label(event: Json, end: rules.State) -> str:
    kind: str = event["kind"]
    actor = (event.get("tank_id") or "").capitalize()
    target = (event.get("target") or "").capitalize()
    cell = event.get("cell")
    location = f"({cell[0]}, {cell[1]})" if cell is not None else ""
    reason = (event.get("reason") or "").replace("_", " ")
    if kind == "move":
        return f"{actor} moves to {location}"
    if kind == "stop":
        return f"{actor} stops before {location} · {reason}"
    if kind == "shot":
        if reason == "hit":
            return f"{actor} hits {target} for {event['amount']}"
        return f"{actor} shoots at {target} · {reason}"
    if kind == "destroyed":
        return f"{actor} destroyed"
    if kind == "score":
        return f"{event['team'].capitalize()} earns {event['amount']} relay point"
    if kind == "contested":
        return f"{event['team'].capitalize()} attack on relay contested"
    if kind == "result":
        outcome = "Draw" if end.winner == "draw" else f"{end.winner} wins".capitalize()
        return f"{outcome} · {reason}"
    return kind.replace("_", " ").capitalize()


def explain_stops(graph: Graph, row: Json, start: rules.State) -> None:
    """Associate concurrent route claims using positions at the beginning of the step."""
    prefix = f"r{row['number']}:"
    movement = [(i, e) for i, e in enumerate(row["events"]) if e["kind"] in ("move", "stop")]
    for idx, event in movement:
        if event["kind"] != "stop":
            continue
        step = event["step"]
        dest = tuple(event["cell"])
        tank = event["tank_id"]
        eid = f"{prefix}e{idx}"
        if event["reason"] == "same_destination":
            others = [
                other["tank_id"]
                for _, other in movement
                if other["step"] == step
                and other["tank_id"] != tank
                and tuple(other["cell"]) == dest
            ]
            require(bool(others), "No competing claim on a shared destination")
            for unit in others:
                graph.edge(
                    prefix + "order:" + unit,
                    eid,
                    "rule",
                    f"{unit.capitalize()} claimed the same cell",
                )
            continue
        prior_positions = {
            unit: t.position for unit, t in start.tanks.items() if unit in start.living
        }
        cell_source: dict[str, str] = {}
        for j, earlier in movement:
            if earlier["step"] < step and earlier["kind"] == "move":
                unit = earlier["tank_id"]
                prior_positions[unit] = tuple(earlier["cell"])
                cell_source[unit] = f"{prefix}e{j}"
        blocker = next((k for k, pos in prior_positions.items() if pos == dest), None)
        if blocker is None:
            raise ValueError("Blocked destination lacks an occupant")
        graph.edge(
            cell_source.get(blocker, prefix + "observation"),
            eid,
            "rule",
            f"{blocker.capitalize()} occupied the destination",
        )
        if event["reason"] == "swap":
            graph.edge(
                prefix + "order:" + blocker, eid, "rule", "Opposing route tried to swap cells"
            )
        else:
            blocked = next(
                (
                    j
                    for j, other in movement
                    if other["tank_id"] == blocker
                    and other["kind"] == "stop"
                    and other["step"] <= step
                ),
                None,
            )
            if blocked is None:
                graph.edge(
                    prefix + "order:" + blocker,
                    eid,
                    "rule",
                    f"{blocker.capitalize()} had no move to vacate the cell",
                )
            else:
                graph.edge(
                    f"{prefix}e{blocked}",
                    eid,
                    "rule",
                    f"{blocker.capitalize()} could not vacate the cell",
                )


def trace_effects(graph: Graph, row: Json, start: rules.State) -> None:
    n = row["number"]
    prefix = f"r{n}:"
    end = rules.State.model_validate(row["state"])
    position: dict[str, str] = {}
    hits: dict[str, list[tuple[str, int]]] = defaultdict(list)
    deaths: dict[str, str] = {}
    scores: dict[str, str] = {}
    for idx, event in enumerate(row["events"]):
        kind, tank, target = event["kind"], event.get("tank_id"), event.get("target")
        detail = dict(event)
        fields: Json = {"eventIndex": idx}
        if tank:
            fields.update(tank=tank, team=rules.team_of(tank))
        if event.get("team"):
            fields["team"] = event["team"]
        eid = graph.node(
            prefix + f"e{idx}", "event", n, event_label(event, end), ARCHIVE, detail, **fields
        )
        graph.edge(prefix + "resolve", eid, "contains", "Event in resolved round")
        if kind in ("move", "stop"):
            graph.edge(prefix + "order:" + tank, eid, "rule", "Ordered route")
            if tank in position:
                graph.edge(position[tank], eid, "rule", "Previous cell on this route")
            if kind == "move":
                position[tank] = eid
        elif kind == "shot":
            graph.edge(prefix + "order:" + tank, eid, "rule", "Selected attack and target")
            for unit_id, role in ((tank, "Firing position"), (target, "Target position")):
                graph.edge(position.get(unit_id, prefix + "observation"), eid, "rule", role)
            origin, dest = end.tanks[tank].position, end.tanks[target].position
            detail["ruleFacts"] = {
                "shooterCell": list(origin),
                "targetCell": list(dest),
                "distance": abs(origin[0] - dest[0]) + abs(origin[1] - dest[1]),
                "weapon": rules.weapon_for(start.tanks[tank].loadout).model_dump(mode="json"),
            }
            if event["reason"] == "hit":
                hits[target].append((eid, event["amount"]))
        elif kind == "destroyed":
            detail["ruleFacts"] = {"startingHull": start.tanks[tank].hull, "remainingHull": 0}
            graph.edge(prefix + "observation", eid, "rule", "Hull before simultaneous damage")
            for shot, amount in hits[tank]:
                graph.edge(shot, eid, "rule", f"Contributed {amount} hull damage")
            deaths[tank] = eid
        elif kind in ("score", "contested"):
            side = event["team"]
            relay = rules.enemy_relay(start, f"{side}-1")
            occupants = [t for t in end.living if end.tanks[t].position in relay]
            detail["ruleFacts"] = {
                "survivingOccupants": occupants,
                "teamScoreAfter": end.scores[side],
            }
            for unit in occupants:
                graph.edge(
                    position.get(unit, prefix + "observation"),
                    eid,
                    "rule",
                    f"{unit.capitalize()} occupied relay after combat",
                )
            if kind == "score":
                scores[side] = eid
        elif kind == "result":
            detail["ruleFacts"] = {
                "winner": end.winner,
                "scores": dict(end.scores),
                "remainingHull": {t: u.hull for t, u in end.tanks.items()},
            }
            if event["reason"] == "elimination" or event["reason"].startswith("mutual_destruction"):
                for unit, death in deaths.items():
                    if event["reason"] != "elimination" or rules.team_of(unit) != end.winner:
                        graph.edge(death, eid, "rule", "Eliminated tank on depleted side")
            elif event["reason"] in ("enemy_relay", "simultaneous_relay_target"):
                for side, score in scores.items():
                    if end.scores[side] == rules.SCORE_TARGET:
                        graph.edge(score, eid, "rule", "Reached the relay target")
            elif event["reason"].startswith("round_limit"):
                graph.edge(prefix + "observation", eid, "rule", "Round limit and opening totals")
                for score in scores.values():
                    graph.edge(score, eid, "rule", "Counted in the final relay totals")
                if event["reason"] != "round_limit_points":
                    for fired in hits.values():
                        for shot, _ in fired:
                            graph.edge(shot, eid, "rule", "Damage counted in the final hull totals")
    explain_stops(graph, row, start)


def build_trace(wrapper: Json, fixture_id: str, *, public_pilot: str | None = None) -> Json:
    case = wrapper["result"]
    digest = hashlib.sha256(compact(case)).hexdigest()
    require(digest == wrapper["result_sha256"], "Case result digest mismatch")
    graph = Graph()
    if public_pilot is None:
        require(wrapper["case_id"] == case["id"], "Case identity mismatch")
        setup(graph, case)
    else:
        # The public recording has no provider receipts or original workflow identifiers.
        # Derive a stable replay identity from its five public fields.
        require(wrapper["case_id"] == digest, "Public recording identity mismatch")
        case = {**case, "id": digest}
        graph.node(
            "setup",
            "setup",
            0,
            "Match setup",
            ARCHIVE,
            {
                "caseId": digest,
                "board": case["board"],
                "initialState": case["initial"],
                "pilots": dict.fromkeys(rules.TEAMS, public_pilot),
            },
        )
    journal, receipts = replay(case)
    locks: dict[int, list[OrderLocked]] = defaultdict(list)
    resolutions: dict[int, RoundResolved] = {}
    for fact in journal.records:
        if isinstance(fact, OrderLocked):
            locks[fact.payload.round].append(fact)
        elif isinstance(fact, RoundResolved):
            resolutions[fact.payload.number] = fact
        else:
            raise ValueError("An order-only replay cannot include a rewind")
    start = journal.initial
    for row in case["rounds"]:
        n = row["number"]
        prefix = f"r{n}:"
        current = locks[n]
        resolution = resolutions[n]
        obs = graph.node(
            prefix + "observation",
            "observation",
            n,
            f"Round {n} opening board",
            REPLAY,
            {
                "observationId": current[0].payload.observation_id,
                "state": start.model_dump(mode="json"),
            },
        )
        graph.edge(
            "setup" if n == 1 else f"r{n - 1}:state", obs, "input", "Board before any order locked"
        )
        for side in rules.TEAMS:
            tanks = [t for t in start.living if rules.team_of(t) == side]
            detail: Json
            if public_pilot is not None:
                label = public_pilot
                source = "Orders grouped by side from the public replay. No planning receipt."
                detail = {"model": public_pilot, "tanks": tanks}
            else:
                seat = case["seats"][side]
                scripted = seat["kind"] == "scripted"
                label = "scripted policy" if scripted else seat["model"]
                source = "Scripted provider recorded in the match archive." if scripted else RECEIPT
                detail = {
                    "model": seat["model"],
                    "provider": seat["kind"],
                    "role": seat["role"],
                    "tanks": tanks,
                }
                if not scripted:
                    receipt = seat["planningReceipts"][n - 1]
                    detail.update(
                        {
                            k: receipt[k]
                            for k in (
                                "round",
                                "contextBytes",
                                "contextSha256",
                                "strategyPromptBytes",
                                "strategyPromptSha256",
                            )
                            if k in receipt
                        }
                    )
                    detail["currentMatchHistoryRounds"] = list(range(1, n))
            plan = graph.node(
                prefix + "plan:" + side,
                "plan",
                n,
                f"{side.capitalize()} · {label}",
                source,
                detail,
                team=side,
            )
            graph.edge(obs, plan, "input", "Shared opening board")
            if detail.get("contextBytes"):
                graph.edge("context", plan, "input", "Prior history matched planning receipt")
        cause_nodes: dict[str, str] = {}
        for lock in current:
            command = lock.payload
            tank, side = command.tank_id, rules.team_of(command.tank_id)
            order = command.order
            action = f"attack {order.target}" if order.target else "hold fire"
            summary = f"move {len(order.path)}, {action}" if order.path else action
            oid = graph.node(
                prefix + "order:" + tank,
                "order",
                n,
                f"{tank.capitalize()} · {summary}",
                "Order recorded in the match. Command identity reconstructed.",
                {
                    **command.model_dump(mode="json"),
                    "plannedPressureCost": rules.order_cost(start, tank, order),
                },
                tank=tank,
                team=side,
            )
            graph.edge(prefix + "plan:" + side, oid, "output", "Selected order")
            lid = graph.node(
                prefix + "lock:" + tank,
                "lock",
                n,
                f"{tank.capitalize()} locked",
                REPLAY,
                {
                    "eventId": lock.event_id,
                    "causedBy": lock.caused_by,
                    "receipt": receipts[command.command_id],
                },
                tank=tank,
                team=side,
            )
            require(
                lock.caused_by == (command.command_id,)
                and receipts[command.command_id]["receipt_id"] == lock.event_id,
                "Lock identity or parent differs from accepted command",
            )
            graph.edge(oid, lid, "cause", "Command accepted")
            cause_nodes[lock.event_id] = lid
        resolved = graph.node(
            prefix + "resolve",
            "resolve",
            n,
            f"Round {n} resolved",
            REPLAY,
            {
                "eventId": resolution.event_id,
                "causedBy": resolution.caused_by,
                "eventCount": len(row["events"]),
            },
        )
        require(
            len(resolution.caused_by) == len(current)
            and set(resolution.caused_by) == set(cause_nodes),
            "Resolution parent set differs from the living tanks' locks",
        )
        for parent in resolution.caused_by:
            graph.edge(cause_nodes[parent], resolved, "cause", "Required order lock")
        trace_effects(graph, row, start)
        state = graph.node(
            prefix + "state",
            "state",
            n,
            "Final board" if row["state"]["winner"] else f"Board after round {n}",
            ARCHIVE,
            row["state"],
        )
        graph.edge(resolved, state, "output", "Authoritative board state")
        effects = {
            "move": "Completed movement counted in position and pressure",
            "stop": "Route ended before the attempted cell",
            "shot": "Attack resolved in the round's hull and pressure accounting",
            "destroyed": "Tank ended the round with zero hull",
            "score": "Point added to the round's relay totals",
            "contested": "Contested relay earned zero points",
            "result": "Verdict recorded on the terminal board",
        }
        for idx, event in enumerate(row["events"]):
            graph.edge(prefix + f"e{idx}", state, "rule", effects[event["kind"]])
        start = resolution.payload.state
    return {
        "version": 1,
        "fixtureId": fixture_id,
        "caseId": case["id"],
        "resultSha256": digest,
        "source": "Recorded case and deterministic SquadWorkflow replay of its orders.",
        "roundCount": len(case["rounds"]),
        "nodes": list(graph.nodes.values()),
        "edges": graph.edges,
    }


def export(site: Path, dest: Path) -> None:
    season = json.loads((site / "season.json").read_bytes())
    pending = {}
    for fixture in season["games"]:
        key = fixture["id"]
        require(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key) is not None and key not in pending,
            f"Invalid or duplicate fixture ID {key}",
        )
        require(fixture["record"] == f"records/{key}.json", f"Unexpected record path for {key}")
        raw = (site / fixture["record"]).read_bytes()
        require(
            hashlib.sha256(raw).hexdigest() == fixture["recordSha256"],
            f"Record digest mismatch for {key}",
        )
        wrapper = json.loads(raw)
        require(
            (wrapper["case_id"], wrapper["result_sha256"], wrapper["experiment_id"])
            == (fixture["caseId"], fixture["resultSha256"], fixture.get("experimentId", key)),
            f"Fixture identity mismatch for {key}",
        )
        case = wrapper["result"]
        require(
            (
                len(case["rounds"]),
                case["winner"],
                case["reason"],
                case["rounds"][-1]["state"]["scores"],
            )
            == (fixture["rounds"], fixture["winner"], fixture["reason"], fixture["relay"]),
            f"Fixture outcome mismatch for {key}",
        )
        pending[key] = compact(build_trace(wrapper, key)) + b"\n"
    dest.mkdir(exist_ok=True, parents=True)
    for key, payload in pending.items():
        with tempfile.NamedTemporaryFile(dir=dest, delete=False) as f:
            temp = Path(f.name)
        try:
            temp.write_bytes(payload)
            os.chmod(temp, 0o644)
            temp.replace(dest / f"{key}.json")
        finally:
            temp.unlink(missing_ok=True)
    print(f"Exported {len(pending)} verified match traces to {dest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--site",
        type=Path,
        required=True,
        help="Season directory containing season.json and records/",
    )
    parser.add_argument(
        "--dest", type=Path, help="Trace output directory (defaults to SITE/traces)"
    )
    args = parser.parse_args()
    export(args.site, args.dest or args.site / "traces")
