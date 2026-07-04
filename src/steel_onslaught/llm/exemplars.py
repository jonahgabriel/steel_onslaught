"""Exemplar extraction + injection formatting — pure COMPUTE (exemplar doc §3).

Extraction is a pure function over ``(ledger events, slice refs)``: given the
events of the referenced matches and a pack's explicit slice references,
materialize the formatted exemplar text. Deterministic — no clock, no I/O, no
global random (enforced by the source-scan purity gate in
``tests/llm/test_exemplars.py``, the same discipline as ``learning/loop.py``).
Callers own the effect boundary (reading a SQLite ledger into envelopes).

This module also owns the two ledger-facing honesty checks that need events:

- :func:`verify_pack_extraction` — a pack whose ``content``/``content_hash``
  does not match its re-extracted slice fails LOUDLY
  (:class:`ExemplarPackIntegrityError`).
- :func:`verify_pack_lineage` — the no-silent-feedback-loop guard (design
  §4.2): a pack whose slices reference a match whose MATCH_STARTED records
  active exemplar packs is REFUSED (:class:`ExemplarLineageError`) unless
  every such pack id is declared in the pack's ``lineage`` ancestry field.

Injection formatting (:func:`format_exemplar_addendum`) is the prompt-assembly
half: the LLM pilot appends this addendum to its persona system prompt. WHICH
packs a pilot sees is experiment config (``so run --exemplar-a/-b`` refs, the
runner's ``exemplar_packs_override``), never code — nothing here or in
``llm/pilot.py`` names a pack id.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from steel_onslaught.contracts.exemplar import (
    ExemplarLineageError,
    ExemplarPackIntegrityError,
    ExemplarProjection,
    exemplar_content_hash,
)
from steel_onslaught.contracts.pilot_overlay import ModelSOResolvedPilotRecord
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType

if TYPE_CHECKING:
    from collections.abc import Sequence

    from steel_onslaught.contracts.exemplar import (
        ModelSOExemplarPack,
        ModelSOExemplarSliceRef,
    )

# The event types an exemplar slice may reference. Anything else fails loudly
# (explicit contract, never a silent skip). PLAN_COMMITTED joins the decision
# family so card-Phase-2 plan-phase exemplars need no extractor change.
SUPPORTED_EXEMPLAR_EVENT_TYPES = frozenset(
    {
        SOEventType.PILOT_DECISION_MADE,
        SOEventType.PLAN_COMMITTED,
        SOEventType.VICTORY_DECLARED,
    }
)


def _format_params(params: dict[str, object]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(params.items()))


def _format_decision(env: ModelSOEventEnvelope, projection: ExemplarProjection) -> str:
    payload = env.payload
    rationale = payload.get("rationale")
    if projection is ExemplarProjection.RATIONALE_ONLY:
        # Doctrine prose only — no action, params, or confidence.
        return f"tick {env.tick}: {rationale}" if rationale else f"tick {env.tick}:"
    action = str(payload.get("action", ""))
    raw_params = payload.get("action_params", {})
    params = raw_params if isinstance(raw_params, dict) else {}
    confidence = payload.get("confidence", 0.0)
    line = f"tick {env.tick}: {action}({_format_params(params)}) confidence={confidence}"
    if projection is ExemplarProjection.ACTION_ONLY:
        # Action distribution only — rationale prose dropped.
        return line
    if rationale:
        line += f" :: {rationale}"
    return line


def _format_plan(env: ModelSOEventEnvelope, projection: ExemplarProjection) -> str:
    payload = env.payload
    rationale = payload.get("rationale")
    if projection is ExemplarProjection.RATIONALE_ONLY:
        return f"tick {env.tick}: {rationale}" if rationale else f"tick {env.tick}:"
    registers = payload.get("registers", [])
    cards = ", ".join(
        str(register.get("card_id", "")) for register in registers if isinstance(register, dict)
    )
    line = f"tick {env.tick}: plan_committed[{cards}]"
    if projection is ExemplarProjection.ACTION_ONLY:
        return line
    if rationale:
        line += f" :: {rationale}"
    return line


def _format_victory(env: ModelSOEventEnvelope, projection: ExemplarProjection) -> str:
    # Channel-neutral: the match outcome is neither action-mix nor rationale,
    # so it rides IDENTICALLY under every projection (the won/lost signal never
    # confounds the action-vs-rationale ablation contrast).
    payload = env.payload
    return f"outcome: winner={payload.get('winner_player_id')} ({payload.get('reason')})"


_FORMATTERS = {
    SOEventType.PILOT_DECISION_MADE: _format_decision,
    SOEventType.PLAN_COMMITTED: _format_plan,
    SOEventType.VICTORY_DECLARED: _format_victory,
}


def extract_exemplar_text(
    events: Sequence[ModelSOEventEnvelope],
    slices: Sequence[ModelSOExemplarSliceRef],
    *,
    projection: ExemplarProjection = ExemplarProjection.FULL,
) -> str:
    """Pure extraction: ``(ledger events, slice refs) -> formatted exemplar text``.

    Deterministic in its inputs. Each slice's ``event_ids`` list is the order
    authority (explicit in the contract). A referenced event id that is absent
    from *events*, or one whose type is outside
    :data:`SUPPORTED_EXEMPLAR_EVENT_TYPES`, raises
    :class:`ExemplarPackIntegrityError` loudly.

    *projection* selects which decision channel is materialized (Phase-1
    ablation). ``FULL`` (default) is byte-identical to the pre-Phase-1
    extractor; ``ACTION_ONLY`` drops rationale prose; ``RATIONALE_ONLY`` drops
    the action distribution. ``VICTORY_DECLARED`` outcome lines are identical
    under every projection.
    """
    by_key: dict[tuple[str, str], ModelSOEventEnvelope] = {
        (env.match_id, env.event_id): env for env in events
    }
    blocks: list[str] = []
    for slice_ref in slices:
        lines = [f"match {slice_ref.match_id}:"]
        for event_id in slice_ref.event_ids:
            env = by_key.get((slice_ref.match_id, event_id))
            if env is None:
                raise ExemplarPackIntegrityError(
                    f"missing_event: slice for match {slice_ref.match_id!r} references "
                    f"event_id {event_id!r} which is not present in the supplied "
                    f"ledger events — cannot honestly re-extract"
                )
            formatter = _FORMATTERS.get(env.event_type)
            if formatter is None:
                supported = ", ".join(sorted(t.value for t in SUPPORTED_EXEMPLAR_EVENT_TYPES))
                raise ExemplarPackIntegrityError(
                    f"unsupported_exemplar_event_type: event {event_id!r} is "
                    f"{env.event_type.value!r}; exemplar slices may only reference "
                    f"[{supported}]"
                )
            lines.append(formatter(env, projection))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def verify_pack_extraction(
    pack: ModelSOExemplarPack, events: Sequence[ModelSOEventEnvelope]
) -> None:
    """A pack whose hash does not match its re-extracted content fails loudly.

    Re-extraction re-applies the pack's declared ``projection`` so a redacted
    variant self-checks against its source ledger exactly like a full pack.
    """
    extracted = extract_exemplar_text(events, pack.slices, projection=pack.projection)
    if extracted != pack.content:
        raise ExemplarPackIntegrityError(
            f"content_mismatch: pack {pack.pack_id!r} content (hash "
            f"{pack.content_hash}) does not match re-extraction from its ledger "
            f"slices (hash {exemplar_content_hash(extracted)}); the ledger or the "
            f"pack drifted since curation — refusing to validate"
        )


def collect_active_pack_ids(
    events: Sequence[ModelSOEventEnvelope], match_id: str
) -> tuple[str, ...]:
    """Exemplar pack ids MATCH_STARTED records as active for *match_id*.

    Reads every seat's resolved pilot record. Pre-exemplar ledgers (no
    ``pilots`` field, or records without ``exemplar_packs``) yield ``()``.
    Raises :class:`ExemplarLineageError` when the match has no MATCH_STARTED
    in *events* — lineage cannot be verified against an absent record
    (fail-closed, never fail-open).
    """
    started = [
        env
        for env in events
        if env.match_id == match_id and env.event_type is SOEventType.MATCH_STARTED
    ]
    if not started:
        raise ExemplarLineageError(
            f"missing_match_started: no MATCH_STARTED for match {match_id!r} in the "
            f"supplied events — cannot verify exemplar lineage (fail-closed)"
        )
    active: list[str] = []
    for env in started:
        for raw_record in env.payload.get("pilots") or []:
            record = ModelSOResolvedPilotRecord.model_validate(raw_record)
            for applied in record.exemplar_packs:
                if applied.pack_id not in active:
                    active.append(applied.pack_id)
    return tuple(active)


def verify_pack_lineage(pack: ModelSOExemplarPack, events: Sequence[ModelSOEventEnvelope]) -> None:
    """No silent feedback loops (design §4.2) — mechanical, not doctrinal.

    REFUSES a pack whose slice references point at a match whose MATCH_STARTED
    records active exemplar packs, unless every such pack id is explicitly
    declared in the pack's ``lineage`` ancestry field. Exemplar-fed matches
    never auto-enter a pack; second-generation packs declare their ancestry.
    """
    declared = set(pack.lineage)
    for slice_ref in pack.slices:
        active = collect_active_pack_ids(events, slice_ref.match_id)
        undeclared = [pack_id for pack_id in active if pack_id not in declared]
        if undeclared:
            raise ExemplarLineageError(
                f"undeclared_exemplar_lineage: pack {pack.pack_id!r} references match "
                f"{slice_ref.match_id!r} whose MATCH_STARTED records active exemplar "
                f"packs {undeclared} that are not declared in the pack's lineage "
                f"field; exemplar-fed matches never auto-enter a pack — declare the "
                f"ancestry explicitly or curate from a clean match"
            )


def verify_pack_against_ledger(
    pack: ModelSOExemplarPack, events: Sequence[ModelSOEventEnvelope]
) -> None:
    """Full pack validation against its source ledger: extraction + lineage."""
    verify_pack_extraction(pack, events)
    verify_pack_lineage(pack, events)


def format_exemplar_addendum(packs: Sequence[ModelSOExemplarPack]) -> str:
    """The prompt-injection addendum for *packs* (empty string for none).

    Appended verbatim to the persona system prompt by the LLM pilot. Pure and
    deterministic in *packs*; provenance is stated inline so the model knows
    the trace is another pilot's, not its own history.
    """
    if not packs:
        return ""
    blocks: list[str] = [
        "\n\n--- EXEMPLAR TRACES (recorded decisions from another pilot; "
        "study the reasoning, then decide for yourself) ---"
    ]
    for index, pack in enumerate(packs, start=1):
        provenance = pack.provenance
        source_bits = [f"source={provenance.pilot_kind}"]
        if provenance.model_id is not None:
            source_bits.append(f"model={provenance.model_id}")
        if provenance.persona_id is not None:
            source_bits.append(f"persona={provenance.persona_id}")
        blocks.append(
            f"[exemplar {index}: {' '.join(source_bits)} pack={pack.pack_id}]\n{pack.content}"
        )
    return "\n".join(blocks)


__all__ = [
    "SUPPORTED_EXEMPLAR_EVENT_TYPES",
    "collect_active_pack_ids",
    "extract_exemplar_text",
    "format_exemplar_addendum",
    "verify_pack_against_ledger",
    "verify_pack_extraction",
    "verify_pack_lineage",
]
