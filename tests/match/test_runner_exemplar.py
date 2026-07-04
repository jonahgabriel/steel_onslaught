"""MATCH_STARTED exemplar-pack provenance — exemplar cross-pollination Phase 0.

Design authority: docs/plans/2026-07-03-exemplar-cross-pollination-design.md
§4.1: MATCH_STARTED records the active exemplar pack ids + content hashes per
seat, so an exemplar-fed match is never confusable with a clean one. The
runner enforces record/carriage coupling mechanically: packs must be both
CARRIED (bound into the seat's LLM pilot prompt) and RECORDED (on the seat's
resolved pilot record) — any half-configuration refuses to start the match.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.exemplar import (
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    exemplar_content_hash,
)
from steel_onslaught.contracts.pilot import ModelSOPilotSpec
from steel_onslaught.contracts.pilot_overlay import ModelSOResolvedPilotRecord
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.llm.pilot import LLMPilot
from steel_onslaught.llm.stub import StubLlmClient
from steel_onslaught.match.runner import MatchRunner, load_loadout, pilot_from_spec

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

_PACK_CONTENT = (
    "match match.test.0002:\n"
    "tick 2: move(direction=toward_enemy) confidence=0.8 :: Close and engage.\n"
    "outcome: winner=player.a (last_mech_standing)"
)

_PACK = ModelSOExemplarPack(
    pack_id="pack.test.runner_v1",
    display_name="Runner Test Pack",
    provenance=ModelSOExemplarProvenance(
        pilot_kind="llm", model_id="glm-5.2", persona_id="berserker"
    ),
    slices=(ModelSOExemplarSliceRef(match_id="match.test.0002", event_ids=("01EVENTAAAA",)),),
    content=_PACK_CONTENT,
    content_hash=exemplar_content_hash(_PACK_CONTENT),
)


def _run(**kwargs: Any) -> list[ModelSOEventEnvelope]:
    bus = InProcessEventBus()
    collected: list[ModelSOEventEnvelope] = []
    bus.subscribe(collected.append)
    MatchRunner(
        match_id="match.exemplar-runner-test",
        seed=4242,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=3,
        **kwargs,
    ).run()
    return collected


def _stub_llm_pilot(exemplar_packs: tuple[ModelSOExemplarPack, ...] = ()) -> LLMPilot:
    return LLMPilot.from_persona_id(
        client=StubLlmClient(), persona_id="berserker", exemplar_packs=exemplar_packs
    )


def _record_a() -> ModelSOResolvedPilotRecord:
    return ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id="pilot.llm.berserker",
        pilot_spec_hash="ab" * 32,
        overlays=(),
    )


@pytest.mark.integration
def test_injected_seat_records_pack_id_and_content_hash() -> None:
    events = _run(
        pilots_override={"mech.a.01": _stub_llm_pilot((_PACK,))},
        pilot_records_override={"mech.a.01": _record_a()},
        exemplar_packs_override={"mech.a.01": (_PACK,)},
    )
    started = events[0]
    assert started.event_type is SOEventType.MATCH_STARTED
    record = next(r for r in started.payload["pilots"] if r["mech_id"] == "mech.a.01")
    assert record["exemplar_packs"] == [
        {
            "pack_id": "pack.test.runner_v1",
            "content_hash": _PACK.content_hash,
            "source_pilot_kind": "llm",
            "source_model_id": "glm-5.2",
            "source_persona_id": "berserker",
        }
    ]
    # Seat B is clean: its runner-computed record records no packs.
    record_b = next(r for r in started.payload["pilots"] if r["mech_id"] == "mech.b.01")
    assert record_b["exemplar_packs"] == []
    # Carriage evidence: the seat-A LLM requests name the pack.
    requests = [
        e
        for e in events
        if e.event_type is SOEventType.LLM_COMPLETION_REQUESTED and e.subject.mech_id == "mech.a.01"
    ]
    assert requests, "the exemplar-fed seat made no LLM calls"
    for request in requests:
        assert request.payload["exemplar_pack_ids"] == ["pack.test.runner_v1"]


@pytest.mark.integration
def test_spec_resolved_llm_seat_binds_and_records_packs() -> None:
    """A loadout-resolved LLM seat (no override) gets its packs bound at
    construction and recorded on its runner-computed record."""
    llm_spec = ModelSOPilotSpec.model_validate(
        {
            "id": "pilot.llm.berserker",
            "display_name": "LLM Berserker (Test)",
            "archetype": "llm",
            "lineage": {"parent": "pilot.template.llm"},
            "parameters": {"persona": "berserker", "provider": "stub"},
        }
    )
    pilot = pilot_from_spec(llm_spec, exemplar_packs=(_PACK,))
    assert isinstance(pilot, LLMPilot)
    assert pilot.exemplar_pack_ids == ("pack.test.runner_v1",)


@pytest.mark.integration
def test_exemplar_packs_on_non_llm_spec_fail_loudly() -> None:
    """A heuristic seat has no prompt — binding packs to it must refuse, not
    silently record exemplar provenance that nothing consumed."""
    with pytest.raises(ValueError, match="exemplar_packs_on_non_llm_pilot"):
        _run(exemplar_packs_override={"mech.a.01": (_PACK,)})


@pytest.mark.integration
def test_unknown_exemplar_seat_fails_loudly() -> None:
    with pytest.raises(ValueError, match="unknown_exemplar_seat"):
        _run(exemplar_packs_override={"mech.z.99": (_PACK,)})


@pytest.mark.integration
def test_injected_pilot_without_packs_bound_fails_loudly() -> None:
    """Record-without-carriage: the override declares packs but the injected
    pilot was constructed WITHOUT them — refused."""
    with pytest.raises(ValueError, match="exemplar_binding_mismatch"):
        _run(
            pilots_override={"mech.a.01": _stub_llm_pilot(())},
            pilot_records_override={"mech.a.01": _record_a()},
            exemplar_packs_override={"mech.a.01": (_PACK,)},
        )


@pytest.mark.integration
def test_injected_seat_without_record_fails_loudly() -> None:
    """Carriage-without-record: packs on a seat with no provenance record
    would leave MATCH_STARTED silent about the injection — refused."""
    with pytest.raises(ValueError, match="exemplar_packs_unrecordable"):
        _run(
            pilots_override={"mech.a.01": _stub_llm_pilot((_PACK,))},
            exemplar_packs_override={"mech.a.01": (_PACK,)},
        )


@pytest.mark.integration
def test_non_llm_injected_pilot_with_packs_fails_loudly() -> None:
    class _NotAnLlmPilot:
        def decide(self, observation: object) -> object:  # pragma: no cover
            raise NotImplementedError

    with pytest.raises(ValueError, match="exemplar_packs_on_non_llm_pilot"):
        _run(
            pilots_override={"mech.a.01": _NotAnLlmPilot()},
            pilot_records_override={"mech.a.01": _record_a()},
            exemplar_packs_override={"mech.a.01": (_PACK,)},
        )


@pytest.mark.integration
def test_clean_match_records_no_exemplar_packs() -> None:
    events = _run()
    started = events[0]
    for record in started.payload["pilots"]:
        assert record["exemplar_packs"] == []
