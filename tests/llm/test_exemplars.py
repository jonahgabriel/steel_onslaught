"""Tests for the pure exemplar extraction compute — exemplar doc §3.

Contract under test:
  - ``extract_exemplar_text`` is a PURE, deterministic function of
    ``(ledger events, slice refs)``; the slice's explicit ``event_ids`` list is
    the order authority. Missing events and unsupported event types fail
    LOUDLY (never a silent skip).
  - ``verify_pack_extraction``: a pack whose hash/content does not match its
    re-extracted slice fails loudly.
  - ``verify_pack_lineage`` is the no-silent-feedback-loop guard (§4.2):
    a pack sliced from an exemplar-fed match is REFUSED unless the ancestry is
    declared in ``lineage``; the sanctioned-lineage path passes.
  - ``format_exemplar_addendum`` states provenance inline and is empty for no
    packs.
  - The module source passes the same purity scan as ``learning/loop.py``.
"""

from __future__ import annotations

import importlib.util
import re
from uuid import uuid4

import pytest

from steel_onslaught.contracts.exemplar import (
    ExemplarLineageError,
    ExemplarPackIntegrityError,
    ExemplarProjection,
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    exemplar_content_hash,
)
from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    make_event,
)
from steel_onslaught.llm.exemplars import (
    collect_active_pack_ids,
    extract_exemplar_text,
    format_exemplar_addendum,
    verify_pack_against_ledger,
    verify_pack_extraction,
    verify_pack_lineage,
)

MATCH_ID = "match.test.extract"
_CORR = uuid4()
_SUBJECT = ModelSOEventSubject(mech_id="mech.a.01", player_id="player.a")


def _event(
    event_type: SOEventType,
    payload: dict[str, object],
    *,
    tick: int = 1,
    event_id: str | None = None,
    match_id: str = MATCH_ID,
) -> ModelSOEventEnvelope:
    return make_event(
        match_id=match_id,
        tick=tick,
        sequence_in_tick=0,
        event_type=event_type,
        producer_node="node.test",
        subject=_SUBJECT,
        payload=dict(payload),
        correlation_id=_CORR,
        event_id=event_id,
    )


def _decision(
    *, tick: int, event_id: str, rationale: str | None = "Press the attack."
) -> ModelSOEventEnvelope:
    return _event(
        SOEventType.PILOT_DECISION_MADE,
        {
            "action": "move",
            "action_params": {"direction": "toward_enemy"},
            "reason_code": "llm_decision",
            "confidence": 0.9,
            "considered_actions": [{"action": "move", "score": 0.9}],
            "rationale": rationale,
            "card_id": None,
        },
        tick=tick,
        event_id=event_id,
    )


def _victory(*, event_id: str) -> ModelSOEventEnvelope:
    return _event(
        SOEventType.VICTORY_DECLARED,
        {"winner_player_id": "player.a", "reason": "last_mech_standing"},
        tick=40,
        event_id=event_id,
    )


_EID_1 = "01TESTDECISION000000000001"
_EID_2 = "01TESTDECISION000000000002"
_EID_V = "01TESTVICTORY0000000000001"


def _slice(event_ids: tuple[str, ...]) -> ModelSOExemplarSliceRef:
    return ModelSOExemplarSliceRef(match_id=MATCH_ID, event_ids=event_ids)


def _pack_for(
    events: list[ModelSOEventEnvelope],
    event_ids: tuple[str, ...],
    *,
    lineage: tuple[str, ...] = (),
) -> ModelSOExemplarPack:
    slice_ref = _slice(event_ids)
    content = extract_exemplar_text(events, [slice_ref])
    return ModelSOExemplarPack(
        pack_id="pack.test.extract_v1",
        display_name="Extraction Test Pack",
        provenance=ModelSOExemplarProvenance(
            pilot_kind="llm", model_id="stub", persona_id="berserker"
        ),
        slices=(slice_ref,),
        lineage=lineage,
        content=content,
        content_hash=exemplar_content_hash(content),
    )


# ---------------------------------------------------------------------------
# Extraction — deterministic, loud on bad refs
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_extraction_is_deterministic_and_ordered_by_slice() -> None:
    events = [
        _decision(tick=1, event_id=_EID_1),
        _decision(tick=2, event_id=_EID_2, rationale="Hold the line."),
        _victory(event_id=_EID_V),
    ]
    text_one = extract_exemplar_text(events, [_slice((_EID_1, _EID_2, _EID_V))])
    text_two = extract_exemplar_text(list(reversed(events)), [_slice((_EID_1, _EID_2, _EID_V))])
    assert text_one == text_two  # order authority is the slice, not the input
    assert text_one.startswith(f"match {MATCH_ID}:")
    assert "tick 1: move(direction=toward_enemy) confidence=0.9 :: Press the attack." in text_one
    assert "tick 2: move(direction=toward_enemy) confidence=0.9 :: Hold the line." in text_one
    assert "outcome: winner=player.a (last_mech_standing)" in text_one


@pytest.mark.unit
def test_extraction_omits_rationale_when_absent() -> None:
    events = [_decision(tick=1, event_id=_EID_1, rationale=None)]
    text = extract_exemplar_text(events, [_slice((_EID_1,))])
    assert " :: " not in text


@pytest.mark.unit
def test_missing_event_id_fails_loudly() -> None:
    events = [_decision(tick=1, event_id=_EID_1)]
    with pytest.raises(ExemplarPackIntegrityError, match="missing_event"):
        extract_exemplar_text(events, [_slice((_EID_1, "01NOSUCHEVENT0000000000000"))])


@pytest.mark.unit
def test_unsupported_event_type_fails_loudly() -> None:
    tick_event = _event(SOEventType.MATCH_TICK, {}, tick=1, event_id=_EID_1)
    with pytest.raises(ExemplarPackIntegrityError, match="unsupported_exemplar_event_type"):
        extract_exemplar_text([tick_event], [_slice((_EID_1,))])


# ---------------------------------------------------------------------------
# Projection channels — action-only / rationale-only ablation (Phase-1)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_projection_full_is_byte_identical_to_default() -> None:
    """FULL must equal the pre-Phase-1 extractor byte-for-byte so every pack
    curated before the field existed re-verifies unchanged."""
    events = [
        _decision(tick=1, event_id=_EID_1),
        _decision(tick=2, event_id=_EID_2, rationale="Hold the line."),
        _victory(event_id=_EID_V),
    ]
    slices = [_slice((_EID_1, _EID_2, _EID_V))]
    assert extract_exemplar_text(events, slices) == extract_exemplar_text(
        events, slices, projection=ExemplarProjection.FULL
    )


@pytest.mark.unit
def test_projection_action_only_drops_rationale_keeps_action() -> None:
    events = [_decision(tick=1, event_id=_EID_1), _victory(event_id=_EID_V)]
    text = extract_exemplar_text(
        events, [_slice((_EID_1, _EID_V))], projection=ExemplarProjection.ACTION_ONLY
    )
    assert "tick 1: move(direction=toward_enemy) confidence=0.9" in text
    assert " :: " not in text  # rationale prose gone
    assert "Press the attack." not in text
    # the channel-neutral outcome still rides
    assert "outcome: winner=player.a (last_mech_standing)" in text


@pytest.mark.unit
def test_projection_rationale_only_drops_action_keeps_prose() -> None:
    events = [_decision(tick=1, event_id=_EID_1), _victory(event_id=_EID_V)]
    text = extract_exemplar_text(
        events, [_slice((_EID_1, _EID_V))], projection=ExemplarProjection.RATIONALE_ONLY
    )
    assert "tick 1: Press the attack." in text
    assert "move(" not in text  # action distribution gone
    assert "confidence=" not in text
    # outcome is channel-neutral and still carried
    assert "outcome: winner=player.a (last_mech_standing)" in text


@pytest.mark.unit
def test_projection_rationale_only_handles_missing_rationale() -> None:
    events = [_decision(tick=1, event_id=_EID_1, rationale=None)]
    text = extract_exemplar_text(
        events, [_slice((_EID_1,))], projection=ExemplarProjection.RATIONALE_ONLY
    )
    assert "tick 1:" in text
    assert "move(" not in text


@pytest.mark.unit
def test_projected_pack_self_checks_and_reverifies_against_ledger() -> None:
    """A redacted pack goes through the same integrity path as a full pack:
    content_hash self-check at load + re-extraction (with the pack's declared
    projection) against the source ledger."""
    events = [_decision(tick=1, event_id=_EID_1), _victory(event_id=_EID_V)]
    slice_ref = _slice((_EID_1, _EID_V))
    content = extract_exemplar_text(events, [slice_ref], projection=ExemplarProjection.ACTION_ONLY)
    pack = ModelSOExemplarPack(
        pack_id="pack.test.action_only_v1",
        display_name="Action-only variant",
        provenance=ModelSOExemplarProvenance(
            pilot_kind="llm", model_id="stub", persona_id="berserker"
        ),
        projection=ExemplarProjection.ACTION_ONLY,
        slices=(slice_ref,),
        content=content,
        content_hash=exemplar_content_hash(content),
    )
    verify_pack_extraction(pack, events)  # does not raise


@pytest.mark.unit
def test_projection_mismatch_between_content_and_declared_channel_is_loud() -> None:
    """Declaring ACTION_ONLY but shipping FULL content must fail re-extraction —
    a projected pack cannot be a disguised hand-edit."""
    events = [_decision(tick=1, event_id=_EID_1), _victory(event_id=_EID_V)]
    slice_ref = _slice((_EID_1, _EID_V))
    full_content = extract_exemplar_text(events, [slice_ref])  # FULL bytes
    pack = ModelSOExemplarPack(
        pack_id="pack.test.mislabeled_v1",
        display_name="Mislabeled",
        provenance=ModelSOExemplarProvenance(
            pilot_kind="llm", model_id="stub", persona_id="berserker"
        ),
        projection=ExemplarProjection.ACTION_ONLY,  # claims action-only …
        slices=(slice_ref,),
        content=full_content,  # … but carries FULL bytes
        content_hash=exemplar_content_hash(full_content),
    )
    with pytest.raises(ExemplarPackIntegrityError, match="content_mismatch"):
        verify_pack_extraction(pack, events)


# ---------------------------------------------------------------------------
# verify_pack_extraction — hash/content drift is loud
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_verify_pack_extraction_passes_for_honest_pack() -> None:
    events = [_decision(tick=1, event_id=_EID_1), _victory(event_id=_EID_V)]
    pack = _pack_for(events, (_EID_1, _EID_V))
    verify_pack_extraction(pack, events)  # does not raise


@pytest.mark.unit
def test_verify_pack_extraction_fails_loudly_on_ledger_drift() -> None:
    """The pack was curated from one trace; the events re-supplied differ."""
    events = [_decision(tick=1, event_id=_EID_1)]
    pack = _pack_for(events, (_EID_1,))
    drifted = [_decision(tick=1, event_id=_EID_1, rationale="A different rationale.")]
    with pytest.raises(ExemplarPackIntegrityError, match="content_mismatch"):
        verify_pack_extraction(pack, drifted)


# ---------------------------------------------------------------------------
# No silent feedback loops — the lineage guard (design §4.2)
# ---------------------------------------------------------------------------


def _match_started(
    *, exemplar_pack_ids: tuple[str, ...] = (), match_id: str = MATCH_ID
) -> ModelSOEventEnvelope:
    record: dict[str, object] = {
        "mech_id": "mech.a.01",
        "pilot_spec_id": "pilot.llm.berserker",
        "pilot_spec_hash": "a" * 64,
        "overlays": [],
        "exemplar_packs": [
            {
                "pack_id": pack_id,
                "content_hash": "b" * 64,
                "source_pilot_kind": "llm",
                "source_model_id": "glm-5.2",
                "source_persona_id": "berserker",
            }
            for pack_id in exemplar_pack_ids
        ],
    }
    return _event(
        SOEventType.MATCH_STARTED,
        {"seed": 1, "max_ticks": 40, "mechs": [], "pilots": [record]},
        tick=0,
        event_id="01TESTMATCHSTARTED00000001",
        match_id=match_id,
    )


@pytest.mark.unit
def test_clean_match_passes_the_lineage_guard() -> None:
    events = [_match_started(), _decision(tick=1, event_id=_EID_1)]
    pack = _pack_for(events, (_EID_1,))
    verify_pack_lineage(pack, events)  # does not raise
    verify_pack_against_ledger(pack, events)


@pytest.mark.unit
def test_pre_exemplar_match_started_reads_as_clean() -> None:
    """A MATCH_STARTED without pilots (pre-W-C) or without exemplar_packs
    (pre-exemplar) yields no active packs — the guard passes."""
    started = _event(
        SOEventType.MATCH_STARTED,
        {"seed": 1, "max_ticks": 40, "mechs": []},
        tick=0,
        event_id="01TESTMATCHSTARTED00000001",
    )
    assert collect_active_pack_ids([started], MATCH_ID) == ()


@pytest.mark.unit
def test_exemplar_fed_match_is_refused_without_declared_lineage() -> None:
    """THE feedback-loop refusal: slices from a match whose MATCH_STARTED
    records active exemplar packs never enter a pack silently."""
    events = [
        _match_started(exemplar_pack_ids=("pack.glm.ancestor_v1",)),
        _decision(tick=1, event_id=_EID_1),
    ]
    pack = _pack_for(events, (_EID_1,))
    assert pack.lineage == ()
    with pytest.raises(ExemplarLineageError, match="undeclared_exemplar_lineage") as exc:
        verify_pack_lineage(pack, events)
    assert "pack.glm.ancestor_v1" in str(exc.value)


@pytest.mark.unit
def test_exemplar_fed_match_passes_with_declared_lineage() -> None:
    """The sanctioned path: the same slice IS curatable when the pack declares
    the ancestry explicitly in its lineage field."""
    events = [
        _match_started(exemplar_pack_ids=("pack.glm.ancestor_v1",)),
        _decision(tick=1, event_id=_EID_1),
    ]
    pack = _pack_for(events, (_EID_1,), lineage=("pack.glm.ancestor_v1",))
    verify_pack_lineage(pack, events)  # does not raise
    verify_pack_against_ledger(pack, events)


@pytest.mark.unit
def test_lineage_guard_fails_closed_without_match_started() -> None:
    events = [_decision(tick=1, event_id=_EID_1)]
    pack = _pack_for(events, (_EID_1,))
    with pytest.raises(ExemplarLineageError, match="missing_match_started"):
        verify_pack_lineage(pack, events)


# ---------------------------------------------------------------------------
# Injection formatting
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_addendum_is_empty_for_no_packs() -> None:
    assert format_exemplar_addendum([]) == ""


@pytest.mark.unit
def test_addendum_states_provenance_and_carries_content() -> None:
    events = [_decision(tick=1, event_id=_EID_1)]
    pack = _pack_for(events, (_EID_1,))
    addendum = format_exemplar_addendum([pack])
    assert "EXEMPLAR TRACES" in addendum
    assert "source=llm model=stub persona=berserker" in addendum
    assert f"pack={pack.pack_id}" in addendum
    assert pack.content in addendum


# ---------------------------------------------------------------------------
# Purity — same source-scan gate as learning/loop.py
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_exemplars_purity_source_scan() -> None:
    spec = importlib.util.find_spec("steel_onslaught.llm.exemplars")
    assert spec is not None and spec.origin is not None
    with open(spec.origin, encoding="utf-8") as fh:
        source = fh.read()

    assert "import time" not in source, "exemplars.py must not import time"
    assert "datetime" not in source, "exemplars.py must not reference wall-clock types"
    assert "pathlib" not in source, "exemplars.py must not import I/O modules"
    assert re.search(r"^\s*(import|from)\s+(os|io|sys|time)\b", source, re.MULTILINE) is None, (
        "exemplars.py must not import I/O or clock modules"
    )
    assert "random." not in source, "exemplars.py must not touch random state"
