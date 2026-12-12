"""Portable, replay-verified public experience for the squad transfer experiment."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.pilots import LUNA_MODEL
from steel_onslaught.v2.transfer_contract import MAX_CONTEXT_BYTES, Evaluation, Provider

type Json = dict[str, Any]
type SeatChoice = Literal["red", "blue", "receiver"]
type Kind = Literal["scripted", "codex", "local"]
type Initial = rules.State | Mapping[str, Any] | str
type Label = Annotated[str, Field(min_length=1, max_length=512)]
type Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]

QUESTION_CATALOG = {
    "opener": "What did the source pilot choose in the opening round?",
    "outcomes": "Which games did the source pilot win, lose or draw, and how?",
    "scoring": "When did a side earn or contest relay points?",
    "combat": "Which attacks hit or missed and what damage was recorded?",
}


def _compact(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digest(value: object) -> str:
    return _sha(_compact(value))


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class _Source(_Wire):
    case_id: Label
    group_id: Label
    groups: tuple[Label, ...]
    pilot: Label
    provider_kind: Kind
    seat: rules.Team
    rules_version: str
    initial: rules.State
    orders: Annotated[
        tuple[dict[str, rules.Order], ...], Field(min_length=1, max_length=rules.ROUND_LIMIT)
    ]
    winner: rules.Winner
    reason: Label
    source_report_sha256: Digest
    replay_sha256: Digest
    source_id: Digest


class _Corpus(_Wire):
    version: Literal["squad-lab-corpus.v1"]
    sources: Annotated[tuple[_Source, ...], Field(min_length=1)]


@dataclass(frozen=True)
class Transcript:
    """Verified projection of one source seat; the referee freezes every round."""

    source_id: str
    case_id: str
    group_id: str
    groups: tuple[str, ...]
    pilot: str
    provider_kind: Kind
    seat: rules.Team
    initial_sha256: str
    replay_sha256: str
    initial: rules.State
    rounds: tuple[rules.Round, ...]


def _replay(
    initial: rules.State, orders: Iterable[Mapping[str, rules.Order]]
) -> tuple[rules.Round, ...]:
    state = initial
    resolved = []
    for batch in orders:
        turn = rules.resolve_round(state, batch)
        resolved.append(turn)
        state = turn.state
    if not resolved or state.winner is None:
        raise ValueError("Public source must contain a complete terminal match.")
    return tuple(resolved)


def _replay_hash(initial: rules.State, rounds: Sequence[rules.Round]) -> str:
    return _digest([initial.model_dump(mode="json"), [r.model_dump(mode="json") for r in rounds]])


def _verified(entry: _Source) -> Transcript:
    if entry.rules_version != rules.RULES_VERSION or entry.group_id not in entry.groups:
        raise ValueError("Source rules or group provenance disagree.")
    if (entry.provider_kind == "scripted") != (entry.pilot == "scripted"):
        raise ValueError("Scripted and model pilot identities cannot be interchanged.")
    if _digest(entry.model_dump(mode="json", exclude={"source_id"})) != entry.source_id:
        raise ValueError("Public source content does not match its source ID.")
    rounds = _replay(entry.initial, entry.orders)
    final = rounds[-1].state
    if (final.winner, final.reason) != (entry.winner, entry.reason) or _replay_hash(
        entry.initial, rounds
    ) != entry.replay_sha256:
        raise ValueError("Public source does not reproduce the recorded replay and verdict.")
    return Transcript(
        entry.source_id,
        entry.case_id,
        entry.group_id,
        entry.groups,
        entry.pilot,
        entry.provider_kind,
        entry.seat,
        _digest(entry.initial.model_dump(mode="json")),
        entry.replay_sha256,
        entry.initial,
        rounds,
    )


def _object(value: object, name: str) -> Json:
    if not isinstance(value, dict):
        raise ValueError(f"Missing or invalid source {name}.")
    return value


def _teacher(
    report: Json, requested: SeatChoice, trial_id: str | None
) -> tuple[Json, rules.Team, str, Kind, tuple[str, ...]]:
    version = report.get("version")
    groups: tuple[str, ...] = ()
    kind: Kind
    seat: rules.Team
    if report.get("status", "complete" if version == "squad-lab-case.v1" else None) != "complete":
        raise ValueError("Only a completed source case may be exported.")
    if version == "squad-lab-case.v1":
        battle = _object(report.get("result"), "result")
        inputs = _object(report.get("inputs"), "inputs")
        receiver = report.get("receiver_seat")
        if receiver not in ("red", "blue"):
            raise ValueError("Source case lacks a valid receiver seat.")
        seat = ("red" if receiver == "red" else "blue") if requested == "receiver" else requested
        if seat not in ("red", "blue"):
            raise ValueError("Source case lacks a valid receiver seat.")
        if _digest(battle) != report.get("result_sha256") or battle.get("id") != report.get(
            "case_id"
        ):
            raise ValueError("The completed case result digest or identity disagrees.")
        role = "receiver" if seat == receiver else "opponent"
        provider = Provider.model_validate(inputs.get(role))
        actual = _object(_object(battle.get("seats"), "seats").get(seat), "pilot")
        kind = provider.kind
        name = "scripted" if kind == "scripted" else provider.model
        pilots = _object(battle.get("pilots"), "pilots")
        if (
            kind not in ("scripted", "codex", "local")
            or not isinstance(name, str)
            or not name
            or (actual.get("role"), actual.get("kind"), actual.get("model"), pilots.get(seat))
            != (role, kind, name, name)
        ):
            raise ValueError("Source seat and resolved pilot disagree with the frozen provider.")
        experiment_id = report.get("experiment_id")
        evaluation = Evaluation.model_validate(inputs.get("evaluation"))
        expected_initial = rules.initial_state(
            evaluation.roster, evaluation.mirrored, size=evaluation.size, guilds=evaluation.guilds
        )
        if (
            not isinstance(experiment_id, str)
            or not experiment_id
            or battle.get("evaluation") != evaluation.id
        ):
            raise ValueError("Source case lacks its original experiment or evaluation group.")
        if rules.State.model_validate(battle.get("initial")) != expected_initial:
            raise ValueError("Source opening differs from its frozen evaluation setup.")
        groups = (experiment_id, evaluation.id)
    elif version in ("squad-experiment.v1", "squad-experiment.v2"):
        trials = report.get("trials")
        if not isinstance(trials, list):
            raise ValueError("Missing source trials.")
        choices = [
            x
            for x in trials
            if isinstance(x, dict) and (trial_id is None or x.get("id") == trial_id)
        ]
        if len(choices) != 1:
            raise ValueError("Select exactly one completed trial using its trial ID.")
        battle = choices[0]
        focal = battle.get("seat")
        seat = ("red" if focal == "red" else "blue") if requested == "receiver" else requested
        mode = report.get("pilot")
        if (
            focal not in ("red", "blue")
            or mode not in ("luna", "scripted")
            or report.get("model") != (LUNA_MODEL if mode == "luna" else None)
        ):
            raise ValueError("Invalid historical study pilot provenance.")
        kind = "codex" if seat == focal and mode == "luna" else "scripted"
        name = LUNA_MODEL if kind == "codex" else "scripted"
        groups = ()
    elif version == "squad-guild-trial.v1":
        if requested == "receiver":
            raise ValueError("A two-seat guild trial requires an explicit red or blue source seat.")
        battle, seat = report, requested
        mode = report.get("pilot")
        kind = "codex" if mode == "luna" else "scripted"
        name = LUNA_MODEL if kind == "codex" else "scripted"
        if mode not in ("luna", "scripted") or report.get("pilots") != dict.fromkeys(
            ("red", "blue"), name
        ):
            raise ValueError("Invalid historical guild pilot provenance.")
        groups = ()
    else:
        raise ValueError("Unsupported public source report version.")
    if trial_id is not None and battle.get("id") != trial_id:
        raise ValueError("The selected trial ID disagrees with the source case.")
    if version != "squad-lab-case.v1" and report.get("rulesVersion") != rules.RULES_VERSION:
        raise ValueError("The source rules version is unsupported.")
    return battle, seat, name, kind, groups


def export_transcript(
    report: Json, *, source_seat: SeatChoice, group_id: str, trial_id: str | None = None
) -> Json:
    """Extract only reproducible public facts, deriving identity from the original report."""
    battle, seat, name, kind, training = _teacher(report, source_seat, trial_id)
    initial = rules.State.model_validate(battle.get("initial"))
    raw_rounds = battle.get("rounds")
    if not isinstance(raw_rounds, list) or not 1 <= len(raw_rounds) <= rules.ROUND_LIMIT:
        raise ValueError("Expected a bounded sequence of completed public rounds.")
    public = tuple(rules.Round.model_validate(record) for record in raw_rounds)
    verified = _replay(initial, (record.orders for record in public))
    if public != verified:
        raise ValueError("Source orders do not reproduce the published positions, events or score.")
    end = verified[-1].state
    if (battle.get("winner"), battle.get("reason")) != (end.winner, end.reason):
        raise ValueError("Source terminal winner or reason disagrees with the referee.")
    if report["version"] in ("squad-experiment.v1", "squad-experiment.v2"):
        expected = (
            "draw" if end.winner == "draw" else ("win" if end.winner == battle["seat"] else "loss")
        )
        if battle.get("outcome") != expected:
            raise ValueError("Source focal outcome disagrees with the referee.")
    if report["version"] == "squad-lab-case.v1":
        for team in ("red", "blue"):
            resolved = _object(_object(battle.get("seats"), "seats").get(team), "pilot")
            expected = "draw" if end.winner == "draw" else ("win" if end.winner == team else "loss")
            if resolved.get("outcome") != expected:
                raise ValueError("Source seat outcome disagrees with the referee.")
    entry = {
        "case_id": battle.get("id"),
        "group_id": group_id,
        "groups": list(dict.fromkeys((group_id, *training))),
        "pilot": name,
        "provider_kind": kind,
        "seat": seat,
        "rules_version": rules.RULES_VERSION,
        "initial": initial.model_dump(mode="json"),
        "orders": [{k: o.model_dump(mode="json") for k, o in r.orders.items()} for r in verified],
        "winner": end.winner,
        "reason": end.reason,
        "source_report_sha256": _digest(report),
        "replay_sha256": _replay_hash(initial, verified),
    }
    return _Source.model_validate({**entry, "source_id": _digest(entry)}).model_dump(mode="json")


def _initial_digest(value: Initial) -> str:
    if isinstance(value, str):
        if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError("Expected a canonical SHA-256 held-out initial-state digest.")
        return value
    return _digest(rules.State.model_validate(value).model_dump(mode="json"))


def decode_corpora(
    documents: Sequence[bytes],
    *,
    heldout_case_ids: Iterable[str] = (),
    heldout_group_ids: Iterable[str] = (),
    heldout_initials: Iterable[Initial] = (),
) -> tuple[Transcript, ...]:
    protected_cases, protected_groups = set(heldout_case_ids), set(heldout_group_ids)
    protected_states = {_initial_digest(x) for x in heldout_initials}
    found: list[Transcript] = []
    seen_ids: set[str] = set()
    seen_replays: set[str] = set()
    for document in documents:
        corpus = _Corpus.model_validate_json(document)
        for entry in corpus.sources:
            tr = _verified(entry)
            if (
                tr.case_id in protected_cases
                or protected_groups.intersection(tr.groups)
                or tr.initial_sha256 in protected_states
            ):
                raise ValueError(
                    "Held-out evaluation overlaps a source case, group, or initial state."
                )
            if tr.source_id in seen_ids or tr.replay_sha256 in seen_replays:
                raise ValueError("Duplicate public source or replay in the declared corpora.")
            seen_ids.add(tr.source_id)
            seen_replays.add(tr.replay_sha256)
            found.append(tr)
    return tuple(found)


def load_corpora(
    paths: Sequence[Path],
    *,
    heldout_case_ids: Iterable[str] = (),
    heldout_group_ids: Iterable[str] = (),
    heldout_initials: Iterable[Initial] = (),
) -> tuple[Transcript, ...]:
    return decode_corpora(
        [Path(path).read_bytes() for path in paths],
        heldout_case_ids=heldout_case_ids,
        heldout_group_ids=heldout_group_ids,
        heldout_initials=heldout_initials,
    )


def make_corpus(entries: Sequence[Json]) -> Json:
    document = {"version": "squad-lab-corpus.v1", "sources": list(entries)}
    decode_corpora([_compact(document).encode("utf-8")])
    return document


def _facts(source: Transcript, question: str | None) -> Iterable[Json]:
    prefix = {
        "source": source.source_id,
        "group": source.group_id,
        "pilot": source.pilot,
        "seat": source.seat,
        "size": source.initial.size,
        "mirrored": source.initial.mirrored,
    }
    if question:
        prefix["question"] = question
    if question in (None, "outcomes"):
        end = source.rounds[-1].state
        yield {
            **prefix,
            "fact": "result",
            "roster": {t: unit.loadout for t, unit in source.initial.tanks.items()},
            "guilds": {s: g.model_dump(mode="json") for s, g in source.initial.guilds.items()},
            "winner": end.winner,
            "reason": end.reason,
            "points": dict(end.scores),
            "rounds": len(source.rounds),
            "outcome": "draw"
            if end.winner == "draw"
            else ("win" if source.seat == end.winner else "loss"),
        }
    if question == "outcomes":
        return
    for turn in source.rounds:
        if question in (None, "opener"):
            chosen: Json = {}
            witnessed: Json = {}
            for tank, order in turn.orders.items():
                target = chosen if rules.team_of(tank) == source.seat else witnessed
                target[tank] = order.model_dump(mode="json", exclude_none=True)
            yield {
                **prefix,
                "fact": "orders",
                "round": turn.number,
                "chosen": chosen,
                "witnessed": witnessed,
                "end": {t: list(turn.state.tanks[t].position) for t in turn.orders},
                "points": dict(turn.state.scores),
            }
            if question == "opener":
                return
        if question in ("scoring", "combat"):
            kinds = ("score", "contested") if question == "scoring" else ("shot", "destroyed")
            events = [
                e.model_dump(mode="json", exclude_none=True) for e in turn.events if e.kind in kinds
            ]
            if events:
                yield {
                    **prefix,
                    "fact": question,
                    "round": turn.number,
                    "events": events,
                    "points": dict(turn.state.scores),
                }
    if question in ("scoring", "combat") and not any(
        e.kind in (("score", "contested") if question == "scoring" else ("shot", "destroyed"))
        for r in source.rounds
        for e in r.events
    ):
        yield {**prefix, "fact": question, "events": [], "scope": "entire match"}


def build_context(
    sources: Sequence[Transcript], budget: int, *, questions: Sequence[str] = ()
) -> Json:
    """Pack whole public JSON lines in manifest/source order. The empty payload is zero bytes."""
    if type(budget) is not int or not 0 <= budget <= MAX_CONTEXT_BYTES:
        raise ValueError("Prior context budget must be an integer from zero through 65536 bytes.")
    if (
        len(questions) > 2
        or len(set(questions)) != len(questions)
        or any(q not in QUESTION_CATALOG for q in questions)
    ):
        raise ValueError("Select up to two distinct questions from the public catalog.")
    excerpts: list[Json] = []
    lines: list[str] = []
    used = 0
    if budget:
        # Give each declared source one excerpt per pass. The same ordering gives each
        # selected question a turn before any one source can consume a second excerpt.
        streams = [
            _facts(source, question) for question in questions or (None,) for source in sources
        ]
        for batch in zip_longest(*streams):
            for item in batch:
                if item is None:
                    continue
                line = _compact(item)
                cost = len(line.encode("utf-8")) + bool(lines)
                if used + cost <= budget:
                    lines.append(line)
                    excerpts.append(item)
                    used += cost
    text = "\n".join(lines)
    return {
        "text": text,
        "bytes": used,
        "sha256": _sha(text),
        "source_ids": list(dict.fromkeys(x["source"] for x in excerpts)),
        "questions": list(questions) if budget else [],
        "answered_questions": list(
            dict.fromkeys(x["question"] for x in excerpts if "question" in x)
        ),
        "excerpts": excerpts,
    }
