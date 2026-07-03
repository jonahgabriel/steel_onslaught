"""Replay honesty over a REAL recorded ledger — frontier provider matrix W-C.

When a ledger's ``MATCH_STARTED`` records overlay/spec hashes, re-resolving the
pilot binding against the current environment must fail LOUDLY when the
recorded overlay is missing or has drifted — never silently re-bind a
different model. This suite proves both directions against a genuinely
recorded ledger (runner → SQLite → readback), not a hand-built payload.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOPilotOverlay,
    ModelSOResolvedPilotRecord,
    PilotProvenanceMismatchError,
    load_overlay,
    overlay_content_hash,
    spec_content_hash,
    verify_pilot_provenance,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.llm.pilot import LLMPilot
from steel_onslaught.llm.stub import StubLlmClient
from steel_onslaught.match.runner import MatchRunner, load_loadout

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

MATCH_ID = "match.provenance-honesty"


@pytest.fixture
def recorded(tmp_path: Path) -> tuple[ModelSOResolvedPilotRecord, ModelSOPilotOverlay]:
    """Run one overlay-bound match into a real SQLite ledger and read back the
    seat-A provenance record from MATCH_STARTED."""
    overlay_path = tmp_path / "glm.yaml"
    overlay_path.write_text(
        yaml.safe_dump({"target": "pilot.llm.berserker", "parameters": {"provider": "stub"}}),
        encoding="utf-8",
    )
    overlay = load_overlay(overlay_path)
    registry = PilotSpecRegistry.load()
    composed = registry.resolve_overlay(overlay)

    ledger_path = tmp_path / "ledger.sqlite"
    ledger = SQLiteLedger(ledger_path)
    bus = InProcessEventBus()
    bus.subscribe(ledger.append)
    record = ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id=composed.id,
        pilot_spec_hash=spec_content_hash(composed),
        overlays=(
            ModelSOAppliedOverlay(overlay_id="glm", overlay_hash=overlay_content_hash(overlay)),
        ),
    )
    runner = MatchRunner(
        match_id=MATCH_ID,
        seed=777,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=3,
        pilots_override={
            "mech.a.01": LLMPilot.from_persona_id(client=StubLlmClient(), persona_id="berserker")
        },
        pilot_records_override={"mech.a.01": record},
    )
    runner.run()

    events = list(SQLiteLedger(ledger_path).read_all(MATCH_ID))
    started = events[0]
    assert started.event_type is SOEventType.MATCH_STARTED
    recorded_record = ModelSOResolvedPilotRecord.model_validate(started.payload["pilots"][0])
    assert recorded_record == record  # the ledger is the record of truth
    return recorded_record, overlay


@pytest.mark.integration
def test_recorded_binding_verifies_against_unchanged_environment(
    recorded: tuple[ModelSOResolvedPilotRecord, ModelSOPilotOverlay],
) -> None:
    record, overlay = recorded
    spec = verify_pilot_provenance(
        record, registry=PilotSpecRegistry.load(), overlays={"glm": overlay}
    )
    assert spec_content_hash(spec) == record.pilot_spec_hash


@pytest.mark.integration
def test_missing_overlay_at_reresolution_fails_loudly(
    recorded: tuple[ModelSOResolvedPilotRecord, ModelSOPilotOverlay],
) -> None:
    record, _overlay = recorded
    with pytest.raises(PilotProvenanceMismatchError, match="missing_overlay") as exc:
        verify_pilot_provenance(record, registry=PilotSpecRegistry.load(), overlays={})
    assert record.overlays[0].overlay_hash in str(exc.value)


@pytest.mark.integration
def test_differing_overlay_at_reresolution_fails_loudly(
    recorded: tuple[ModelSOResolvedPilotRecord, ModelSOPilotOverlay],
) -> None:
    """The overlay file was edited since recording (provider re-bound) — the
    replay must refuse, naming recorded vs resolved hashes."""
    record, _overlay = recorded
    drifted = ModelSOPilotOverlay.model_validate(
        {"target": "pilot.llm.berserker", "parameters": {"provider": "glm-5.2"}}
    )
    with pytest.raises(PilotProvenanceMismatchError, match="overlay_hash_mismatch") as exc:
        verify_pilot_provenance(
            record, registry=PilotSpecRegistry.load(), overlays={"glm": drifted}
        )
    message = str(exc.value)
    assert record.overlays[0].overlay_hash in message
    assert overlay_content_hash(drifted) in message
