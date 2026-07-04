"""Exemplar replay honesty over a REAL recorded ledger — exemplar doc §4.1.

When a ledger's ``MATCH_STARTED`` records exemplar pack ids + content hashes,
re-resolving them against the current environment must fail LOUDLY when a
recorded pack is missing or has drifted — never silently re-fold with
different (or absent) exemplar content. This suite proves both directions
against a genuinely recorded ledger (runner → SQLite → readback), not a
hand-built payload — the exact sibling of ``test_provenance_honesty.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.contracts.exemplar import (
    ExemplarProvenanceMismatchError,
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    exemplar_content_hash,
    verify_exemplar_provenance,
)
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOResolvedPilotRecord,
    overlay_content_hash,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.llm.pilot import LLMPilot
from steel_onslaught.llm.stub import StubLlmClient
from steel_onslaught.match.runner import MatchRunner, load_loadout

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

MATCH_ID = "match.exemplar-provenance-honesty"

_PACK_CONTENT = (
    "match match.test.0003:\n"
    "tick 5: vent() confidence=0.7 :: Heat discipline before the next exchange.\n"
    "outcome: winner=player.a (last_mech_standing)"
)

_PACK = ModelSOExemplarPack(
    pack_id="pack.test.honesty_v1",
    display_name="Honesty Test Pack",
    provenance=ModelSOExemplarProvenance(
        pilot_kind="llm", model_id="glm-5.2", persona_id="berserker"
    ),
    slices=(ModelSOExemplarSliceRef(match_id="match.test.0003", event_ids=("01EVENTAAAA",)),),
    content=_PACK_CONTENT,
    content_hash=exemplar_content_hash(_PACK_CONTENT),
)


@pytest.fixture
def recorded(tmp_path: Path) -> ModelSOResolvedPilotRecord:
    """Run one exemplar-fed, overlay-bound match into a real SQLite ledger and
    read back the seat-A provenance record from MATCH_STARTED."""
    overlay_path = tmp_path / "stub.yaml"
    overlay_path.write_text(
        yaml.safe_dump({"target": "pilot.llm.berserker", "parameters": {"provider": "stub"}}),
        encoding="utf-8",
    )
    from steel_onslaught.contracts.pilot_overlay import load_overlay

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
            ModelSOAppliedOverlay(overlay_id="stub", overlay_hash=overlay_content_hash(overlay)),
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
            "mech.a.01": LLMPilot.from_persona_id(
                client=StubLlmClient(), persona_id="berserker", exemplar_packs=(_PACK,)
            )
        },
        pilot_records_override={"mech.a.01": record},
        exemplar_packs_override={"mech.a.01": (_PACK,)},
    )
    runner.run()

    events = list(SQLiteLedger(ledger_path).read_all(MATCH_ID))
    started = events[0]
    assert started.event_type is SOEventType.MATCH_STARTED
    recorded_record = ModelSOResolvedPilotRecord.model_validate(started.payload["pilots"][0])
    # The ledger is the record of truth: the pack id + content hash landed.
    assert [p.pack_id for p in recorded_record.exemplar_packs] == [_PACK.pack_id]
    assert recorded_record.exemplar_packs[0].content_hash == _PACK.content_hash
    return recorded_record


@pytest.mark.integration
def test_recorded_packs_verify_against_unchanged_environment(
    recorded: ModelSOResolvedPilotRecord,
) -> None:
    verified = verify_exemplar_provenance(recorded, packs={_PACK.pack_id: _PACK})
    assert verified == (_PACK,)


@pytest.mark.integration
def test_missing_pack_at_reresolution_fails_loudly(
    recorded: ModelSOResolvedPilotRecord,
) -> None:
    with pytest.raises(ExemplarProvenanceMismatchError, match="missing_exemplar_pack") as exc:
        verify_exemplar_provenance(recorded, packs={})
    assert _PACK.content_hash in str(exc.value)


@pytest.mark.integration
def test_drifted_pack_at_reresolution_fails_loudly(
    recorded: ModelSOResolvedPilotRecord,
) -> None:
    """The pack file was re-curated since recording — the replay must refuse,
    naming recorded vs re-resolved hashes."""
    drifted_content = _PACK_CONTENT + "\ntick 6: move(direction=defensive) confidence=0.6"
    drifted = _PACK.model_copy(
        update={
            "content": drifted_content,
            "content_hash": exemplar_content_hash(drifted_content),
        }
    )
    with pytest.raises(ExemplarProvenanceMismatchError, match="exemplar_pack_hash_mismatch") as exc:
        verify_exemplar_provenance(recorded, packs={_PACK.pack_id: drifted})
    message = str(exc.value)
    assert _PACK.content_hash in message
    assert drifted.content_hash in message
