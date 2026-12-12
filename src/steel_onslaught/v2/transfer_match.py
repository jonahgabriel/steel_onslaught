"""One independently piloted transfer case, resolved by the public squad workflow."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from itertools import permutations
from pathlib import Path
from typing import Any

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2 import transfer_context
from steel_onslaught.v2.pilots import (
    ASTRA_MODEL,
    LUNA_MODEL,
    TERRA_MODEL,
    PilotError,
    luna_available,
    request_codex_json,
)
from steel_onslaught.v2.squad_experiment import (
    Plan,
    Requester,
    _battle,
    _battle_board,
    _luna_plan,
    _other,
    _outcome,
    _parse_choices,
    _scripted,
)
from steel_onslaught.v2.transfer_contract import Arm, Experiment, Provider
from steel_onslaught.v2.transfer_local import local_requester

type Json = dict[str, Any]
type RequesterFactory = Callable[[Provider], Requester | None]

_EMPTY_SHA = hashlib.sha256(b"").hexdigest()


@dataclass
class _SeatRequester:
    request: Requester
    calls: int = 0
    planning_receipts: list[Json] = field(default_factory=list)

    def __call__(self, prompt: str, schema: dict[str, object]) -> str:
        response = self.request(prompt, schema)
        self.calls += 1
        return response

    def plan(self, prompt: str, schema: dict[str, object]) -> str:
        """Measure the prior-games block and strategy value in the submitted planning prompt."""
        _, delimiter, remainder = prompt.partition("\n<prior_games>\n")
        prior_text = remainder.partition("\n</prior_games>\n")[0] if delimiter else ""
        payload = prior_text.encode("utf-8")
        observation = json.loads(prompt.rsplit("\n", 1)[-1])
        receipt = {
            "round": len(self.planning_receipts) + 1,
            "contextBytes": len(payload),
            "contextSha256": hashlib.sha256(payload).hexdigest(),
        }
        if "strategyPrompt" in observation:
            strategy = observation["strategyPrompt"].encode("utf-8")
            receipt["strategyPromptBytes"] = len(strategy)
            receipt["strategyPromptSha256"] = hashlib.sha256(strategy).hexdigest()
        answer = self(prompt, schema)
        self.planning_receipts.append(receipt)
        return answer


def make_requester(
    provider: Provider,
    *,
    codex_home: Path | None = None,
    endpoint_values: Mapping[str, str] | None = None,
) -> Requester | None:
    """Resolve one named provider without contacting it or persisting credentials."""
    if provider.kind == "scripted":
        return None
    if not provider.model:
        raise ValueError("A live transfer provider requires a model ID.")
    if provider.kind == "codex":
        if provider.model not in (LUNA_MODEL, TERRA_MODEL, ASTRA_MODEL):
            raise ValueError("Select a supported Luna, Terra or Astra Codex model ID.")
        if not luna_available():
            raise PilotError("Install the Codex CLI and run codex login on the game host.")
        return partial(request_codex_json, codex_home=codex_home, model=provider.model)
    variable = provider.endpoint_env
    endpoint = (endpoint_values or {}).get(variable) if variable else None
    if not endpoint:
        raise ValueError(f"Set {variable} to the local chat-completions endpoint.")
    return local_requester(provider.model, endpoint=endpoint, generation=provider.generation)


def _questions(
    request: Requester | None, initial: rules.State, seat: rules.Team
) -> tuple[str, ...]:
    catalog = transfer_context.QUESTION_CATALOG
    if request is None:
        # A reproducible fixture chooser. The scripted battle policy does not read answers.
        return tuple(catalog)[:2]
    choices: dict[str, tuple[str, ...]] = {"decline": ()}
    for count in (1, 2):
        for ids in permutations(catalog, count):
            choices[",".join(ids)] = ids
    schema: dict[str, object] = {
        "type": "object",
        "properties": {"selection": {"type": "string", "enum": list(choices)}},
        "required": ["selection"],
        "additionalProperties": False,
    }
    prompt = (
        "You will command a squad in the board game Freight Exchange. Choose up to two "
        "questions about public prior games, in priority order, or decline. Select a menu "
        "label. The current match has not begun.\n"
        + json.dumps(
            {
                "phase": "briefing",
                "seat": seat,
                "board": _battle_board(initial),
                "state": initial.model_dump(mode="json"),
                "questions": catalog,
            },
            separators=(",", ":"),
        )
    )
    answer = _parse_choices(request(prompt, schema))
    selection = answer.get("selection")
    if answer.keys() != {"selection"} or not isinstance(selection, str) or selection not in choices:
        raise PilotError("The model returned an unavailable briefing selection.")
    return choices[selection]


def run_transfer_case(
    case_id: str,
    experiment: Experiment,
    arm: Arm,
    receiver_seat: rules.Team,
    repeat: int,
    *,
    sources: Sequence[transfer_context.Transcript] = (),
    codex_home: Path | None = None,
    endpoint_values: Mapping[str, str] | None = None,
    requester_factory: RequesterFactory | None = None,
) -> Json:
    """Play exactly one fresh match. Only the receiver can receive the prepared corpus text."""
    if receiver_seat not in rules.TEAMS or arm not in experiment.arms:
        raise ValueError("Expected a declared experiment arm and a valid receiver seat.")
    if (not experiment.seat_swaps and receiver_seat != "red") or not (
        type(repeat) is int and 1 <= repeat <= experiment.repeats
    ):
        raise ValueError("This seat or repeat falls outside the configured experiment.")
    if arm.context_bytes and not sources:
        raise ValueError("A context-bearing transfer arm requires verified public sources.")
    evaluation = experiment.evaluation
    initial = rules.initial_state(
        evaluation.roster, evaluation.mirrored, size=evaluation.size, guilds=evaluation.guilds
    )
    if any(
        src.case_id == case_id
        or {experiment.id, evaluation.id}.intersection(src.groups)
        or initial == src.initial
        for src in sources
    ):
        raise ValueError("Held-out evaluation overlaps a source case, group, or initial state.")
    providers = {receiver_seat: experiment.receiver, _other(receiver_seat): experiment.opponent}
    factory = requester_factory or partial(
        make_requester, codex_home=codex_home, endpoint_values=endpoint_values
    )
    requests = {}
    for seat, provider in providers.items():
        request = factory(provider)
        if (request is None) != (provider.kind == "scripted"):
            raise ValueError("Each live provider needs a requester. Scripted seats run locally.")
        requests[seat] = _SeatRequester(request) if request is not None else None

    questions: tuple[str, ...] = ()
    if arm.briefing == "questions":
        questions = _questions(requests[receiver_seat], initial, receiver_seat)
    deliver_sources = sources if arm.briefing == "none" or questions else ()
    context = transfer_context.build_context(
        deliver_sources, arm.context_bytes, questions=questions
    )
    plans: dict[rules.Team, Plan] = {}
    for seat, send in requests.items():
        text = context["text"] if seat == receiver_seat else ""
        plans[seat] = (
            _scripted(seat)
            if send is None
            else _luna_plan(
                seat,
                [],
                None,
                initial.size,
                requester=send.plan,
                context_text=text,
                strategy_prompt=arm.strategy_prompt if seat == receiver_seat else None,
            )
        )
    result = _battle(case_id, initial, plans)
    models = {seat: provider.model or "scripted" for seat, provider in providers.items()}
    result.update(
        {
            "board": _battle_board(initial),
            "pilots": models,
            "seats": {
                seat: {
                    "role": "receiver" if seat == receiver_seat else "opponent",
                    "kind": provider.kind,
                    "model": models[seat],
                    "outcome": _outcome(result["winner"], seat),
                    "contextSha256": (
                        context["sha256"]
                        if seat == receiver_seat and requests[seat] is not None
                        else _EMPTY_SHA
                    ),
                    "modelPromptCalls": send.calls if (send := requests[seat]) else 0,
                    "planningReceipts": send.planning_receipts if send else [],
                }
                for seat, provider in providers.items()
            },
            "context": context,
            "briefing": {
                "mode": arm.briefing,
                "seat": receiver_seat,
                "model": models[receiver_seat],
                "offered": list(transfer_context.QUESTION_CATALOG)
                if arm.briefing == "questions"
                else [],
                "selected": list(questions),
            },
            "arm": arm.id,
            "repeat": repeat,
            "evaluation": evaluation.id,
        }
    )
    return result
