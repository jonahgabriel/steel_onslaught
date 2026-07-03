"""MATCH_STARTED resolved-contract provenance — frontier provider matrix W-C.

Design authority: docs/plans/2026-07-03-frontier-provider-matrix.md §5:
``MATCH_STARTED`` records the resolved pilot-spec content hash per seat plus
each applied overlay id/hash, so a replayed ledger can never silently re-fold
with a different model binding. The optional ``experiment_id`` / ``arm_id``
fields ride the SAME payload change (one payload change, not two) so W-D does
not have to grow this payload again.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOResolvedPilotRecord,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.match.runner import MatchRunner, load_loadout

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _run(**kwargs: Any) -> list[ModelSOEventEnvelope]:
    bus = InProcessEventBus()
    collected: list[ModelSOEventEnvelope] = []
    bus.subscribe(collected.append)
    runner = MatchRunner(
        match_id="match.provenance-test",
        seed=12345,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=3,
        **kwargs,
    )
    runner.run()
    return collected


def _match_started_payload(events: list[ModelSOEventEnvelope]) -> dict[str, Any]:
    first = events[0]
    assert first.event_type is SOEventType.MATCH_STARTED
    return first.payload


@pytest.mark.integration
def test_match_started_records_resolved_spec_hashes_per_seat() -> None:
    payload = _match_started_payload(_run())
    pilots = payload["pilots"]
    assert [record["mech_id"] for record in pilots] == ["mech.a.01", "mech.b.01"]
    registry = PilotSpecRegistry.load()
    for record, loadout_path in zip(pilots, (LOADOUT_A, LOADOUT_B), strict=True):
        spec = registry.resolve(load_loadout(loadout_path))
        assert record["pilot_spec_id"] == spec.id
        assert record["pilot_spec_hash"] == spec_content_hash(spec)
        assert _HEX64.match(record["pilot_spec_hash"])
        assert record["overlays"] == []


@pytest.mark.integration
def test_match_started_omits_experiment_fields_when_absent() -> None:
    """Optional fields are OMITTED (not null) so pre-W-C payload shape is
    preserved byte-for-byte for non-experiment matches."""
    payload = _match_started_payload(_run())
    assert "experiment_id" not in payload
    assert "arm_id" not in payload


@pytest.mark.integration
def test_match_started_carries_experiment_identity_when_set() -> None:
    payload = _match_started_payload(
        _run(experiment_id="exp.ctx-arms-v1", arm_id="arm.exemplar_on")
    )
    assert payload["experiment_id"] == "exp.ctx-arms-v1"
    assert payload["arm_id"] == "arm.exemplar_on"


@pytest.mark.integration
def test_caller_supplied_records_are_recorded_for_override_seats() -> None:
    """The CLI overlay path injects pilots AND their provenance records; the
    runner must record the caller's records verbatim for those seats."""
    registry = PilotSpecRegistry.load()
    spec_a = registry.resolve(load_loadout(LOADOUT_A))
    pilot_a_record = ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id="pilot.llm.berserker",
        pilot_spec_hash="ab" * 32,
        overlays=(ModelSOAppliedOverlay(overlay_id="glm", overlay_hash="cd" * 32),),
    )
    from steel_onslaught.llm.pilot import LLMPilot
    from steel_onslaught.llm.stub import StubLlmClient

    events = _run(
        pilots_override={
            "mech.a.01": LLMPilot.from_persona_id(client=StubLlmClient(), persona_id="berserker")
        },
        pilot_records_override={"mech.a.01": pilot_a_record},
    )
    payload = _match_started_payload(events)
    pilots = payload["pilots"]
    assert [record["mech_id"] for record in pilots] == ["mech.a.01", "mech.b.01"]
    assert pilots[0] == pilot_a_record.model_dump(mode="json")
    # Seat B was NOT overridden: it resolves from its loadout as before, and
    # its provenance is runner-computed (partial override support).
    spec_b = PilotSpecRegistry.load().resolve(load_loadout(LOADOUT_B))
    assert pilots[1]["pilot_spec_id"] == spec_b.id
    assert pilots[1]["pilot_spec_hash"] == spec_content_hash(spec_b)
    assert spec_a is not None  # registry sanity (seat A base resolvable)


@pytest.mark.integration
def test_override_seat_without_record_omits_that_seat() -> None:
    """An injected pilot with no spec provenance (e.g. experimental pilots in
    tests) records nothing for that seat — never a fabricated hash."""
    from steel_onslaught.llm.pilot import LLMPilot
    from steel_onslaught.llm.stub import StubLlmClient

    events = _run(
        pilots_override={
            "mech.a.01": LLMPilot.from_persona_id(client=StubLlmClient(), persona_id="berserker")
        },
    )
    payload = _match_started_payload(events)
    pilots = payload["pilots"]
    assert [record["mech_id"] for record in pilots] == ["mech.b.01"]
