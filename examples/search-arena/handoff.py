"""Let a finished match's Luna pilot revise the tactics paragraph for a successor."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from uuid import UUID

from onex_pilot import OnexPilot
from scenario import _views
from search_rules import Json, legal_orders, model_prompt

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.pilots import LUNA_MODEL, request_luna_json
from steel_onslaught.v2.squad_experiment import _battle_board
from steel_onslaught.v2.transfer_context import _replay
from steel_onslaught.v2.transfer_runner import _bytes, _digest, _sha

VERSION = "search-arena-prompt-handoff.v1"
_SCHEMA = {
    "type": "object",
    "properties": {"instruction": {"type": "string"}},
    "required": ["instruction"],
    "additionalProperties": False,
}


def _instruction(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or value != value.strip()
        or len(value) > 1024
        or not 1 <= len(value.split()) <= 65
    ):
        raise ValueError(
            "Expected a single tactics paragraph of up to 65 words and 1024 characters"
        )
    return value


def _prior_tactics(prior: Json, mentor: rules.Team) -> str | None:
    if (
        not isinstance(prior, dict)
        or prior.get("version") != VERSION
        or not isinstance(prior.get("model"), str)
        or prior.get("sourceSeat") not in rules.TEAMS
        or prior.get("recipientSeat") not in rules.TEAMS
        or not isinstance(prior.get("sourceMatch"), str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+", prior["sourceMatch"])
    ):
        raise ValueError("Invalid predecessor handoff identity")
    if prior["model"] != LUNA_MODEL:
        if not prior["model"] or not isinstance(prior.get("delegationRunId"), str):
            raise ValueError("Missing delegated author identity")
        UUID(prior["delegationRunId"])
    for key in ("sourceResultSha256", "debriefPromptSha256"):
        if not isinstance(prior.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", prior[key]):
            raise ValueError("Invalid digest in predecessor handoff")
    instruction = _instruction(prior.get("instruction"))
    if _sha(instruction.encode()) != prior.get("instructionSha256"):
        raise ValueError("Predecessor tactics disagree with the recorded instruction digest")
    return instruction if prior["recipientSeat"] == mentor else None


def _chosen(view: Json, orders: Mapping[str, rules.Order]) -> dict[str, str]:
    selected = {}
    for tank, menu in legal_orders(view).items():
        for label, order in menu.items():
            if order == orders[tank]:
                selected[tank] = label
                break
        else:
            raise ValueError("Recorded order was unavailable to its pilot when orders locked")
    return selected


def _debrief(case: Json, mentor: rules.Team, *, delegated: bool = False) -> tuple[str, Json]:
    if not isinstance(case, dict) or case.get("version") != "search-arena-case.v1":
        raise ValueError("A full, finished search arena case is required")
    result = case.get("result")
    if not isinstance(result, dict) or _digest(result) != case.get("resultSha256"):
        raise ValueError("Source result does not match its recorded digest")
    match = result.get("id")
    if not isinstance(match, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", match):
        raise ValueError("Invalid predecessor match ID")
    pilots = result.get("pilots")
    if not isinstance(pilots, dict):
        raise ValueError("Missing predecessor pilots")
    if delegated and pilots.get(mentor) != LUNA_MODEL:
        calls = result.get("delegations")
        if not isinstance(calls, list) or not isinstance(result.get("rounds"), list):
            raise ValueError("The predecessor seat needs recorded ONEX planning calls")
        order_calls = [
            c
            for c in calls
            if isinstance(c, dict) and c.get("seat") == mentor and c.get("round") is not None
        ]
        if (
            not order_calls
            or [c.get("round") for c in order_calls] != list(range(1, len(result["rounds"]) + 1))
            or any(
                not c.get("model") or c["model"] != pilots.get(mentor) or not c.get("runId")
                for c in order_calls
            )
        ):
            raise ValueError(
                "A single attributed predecessor model is required to write its own handoff"
            )
    elif pilots.get(mentor) != LUNA_MODEL:
        raise ValueError("The selected predecessor seat must have been played by Luna")
    initial = rules.State.model_validate(result.get("initial"))
    loadouts = {tank: t.loadout for tank, t in initial.tanks.items()}
    if _digest(result.get("board")) != _digest(_battle_board(initial)):
        raise ValueError("Source map disagrees with its initial state")
    settings = {
        "boardSize": initial.size,
        "gridSize": initial.size,
        "mirrored": initial.mirrored,
        "loadouts": loadouts,
        "roundLimit": initial.round_limit,
    }
    for key, expected in settings.items():
        if key in result and _digest(result[key]) != _digest(expected):
            raise ValueError(f"Source {key} disagrees with its initial state")
    if initial != rules.initial_state(
        loadouts,
        initial.mirrored,
        size=initial.size,
        guilds=initial.guilds,
        round_limit=initial.round_limit,
    ):
        raise ValueError("Source must begin at the original match opening")
    rows = result.get("rounds")
    if not isinstance(rows, list) or not 1 <= len(rows) <= initial.round_limit:
        raise ValueError("Source must include a complete sequence of search rounds")
    try:
        published = tuple(rules.Round.model_validate(row) for row in rows)
    except (KeyError, TypeError) as error:
        raise ValueError("Invalid tank in predecessor rounds") from error
    turns = _replay(initial, (turn.orders for turn in published))
    final = turns[-1].state
    if turns != published or (final.winner, final.reason) != (
        result.get("winner"),
        result.get("reason"),
    ):
        raise ValueError("Predecessor rounds or outcome disagree with the referee")
    if "sight" not in result:
        raise ValueError("Missing predecessor sight setting")
    states = [initial, *(turn.state for turn in turns[:-1])]
    views = _views(states, result["sight"])
    if case.get("viewsSha256") != _digest(views) or case["viewsSha256"] != _digest(
        case.get("views")
    ):
        raise ValueError("Source observations disagree with the referee")
    first = views[mentor][0]
    frames = []
    for index, turn in enumerate(turns):
        choices = {team: _chosen(views[team][index], turn.orders) for team in rules.TEAMS}
        view = views[mentor][index]
        frames.append(
            {
                "round": turn.number,
                "own": view["own"],
                "contactsAtLock": view["contacts"],
                "scores": view["scores"],
                "ownChosenOrders": choices[mentor],
            }
        )

    opening_rules = model_prompt(first)[0].split("\n", 1)[0]
    # Canonicalize the nested objects to keep equivalent archived files reproducible.
    payload: Json = {
        "game": match,
        "side": mentor,
        "publicRules": opening_rules,
        "board": json.loads(_bytes(first["board"])),
        "sight": first["sight"],
        "weapons": json.loads(_bytes(first["weapons"])),
        "publicFinal": {
            "winner": final.winner,
            "reason": final.reason,
            "rounds": len(turns),
            "scores": dict(sorted(final.scores.items())),
        },
        "rounds": [
            {key: json.loads(_bytes(value)) for key, value in frame.items()} for frame in frames
        ],
    }
    prior = result.get("handoff")
    if prior is not None:
        tactics = _prior_tactics(prior, mentor)
        if tactics is not None:
            payload["priorTactics"] = tactics
    guild = initial.guilds.get(mentor)
    identity = mentor.title() + (" " + guild.guild.title() if guild else "")
    return identity, payload


def author_handoff(
    case: Json, mentor: rules.Team, recipient: rules.Team, *, onex: OnexPilot | None = None
) -> Json:
    """Request one public instruction from the same model using its verified seat history."""
    if mentor not in rules.TEAMS or recipient not in rules.TEAMS:
        raise ValueError("Expected red or blue for both handoff seats")
    identity, payload = _debrief(case, mentor, delegated=onex is not None)
    prompt = (
        f"You are the {identity} pilot that played this finished abstract board game. "
        "Your side used independent calls, so you are receiving your seat's own decisions "
        "and observations and the public result. Write a short change to the tactics "
        "paragraph of your successor's planning prompt based on this match. Write a "
        "reusable, standalone instruction (one or two sentences, 65 words maximum) for the "
        "next pilot playing this game as either color. You may retain the base guidance if "
        "you learned no worthwhile change. Use only game concepts supported by the rules. "
        "The instruction will be inserted verbatim into the next pilot's prompt. Return "
        "only the instruction."
        "\n" + json.dumps(payload, separators=(",", ":"))
    )
    if onex:
        answer = json.loads(onex.complete(prompt, _SCHEMA, mentor, None))
        model = onex.calls[-1]["model"]
        if model != case["result"]["pilots"][mentor]:
            raise ValueError("ONEX routed the debrief to a different model than the predecessor")
    else:
        answer = json.loads(request_luna_json(prompt, _SCHEMA, None))
        model = LUNA_MODEL
    if not isinstance(answer, dict) or set(answer) != {"instruction"}:
        raise ValueError("Luna must return exactly one tactics instruction")
    sentence = _instruction(answer["instruction"])
    return {
        "version": VERSION,
        "sourceMatch": payload["game"],
        "sourceSeat": mentor,
        "recipientSeat": recipient,
        "sourceResultSha256": case["resultSha256"],
        "model": model,
        **({"delegationRunId": onex.calls[-1]["runId"]} if onex else {}),
        "debriefPromptSha256": _sha(prompt.encode()),
        "instructionSha256": _sha(sentence.encode()),
        "instruction": sentence,
        "publicResult": payload["publicFinal"],
    }
