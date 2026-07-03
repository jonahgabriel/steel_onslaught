"""Tests for pilot-spec overlay composition — frontier provider matrix W-C.

Design authority: docs/plans/2026-07-03-frontier-provider-matrix.md §2.

Contract under test:
  - ``compose(base, overlay) -> ModelSOPilotSpec`` is a PURE function that
    merges an overlay's ``parameters`` patch onto a base spec and re-validates
    the merged dict through the frozen ``ModelSOPilotSpec`` models — an overlay
    can never produce an invalid spec (fail-fast).
  - Overlay files are MINIMAL pure data: ``{target, parameters}`` only — no
    id / display_name / lineage / archetype duplication.
  - For the LLM archetype the entire mutable surface is ``parameters.provider``
    (``ModelSOLlmPilotParams`` = persona + provider, ``extra="forbid"``);
    ``temperature`` stays persona-owned and OUT of overlay reach.
  - ``PilotSpecRegistry.resolve_overlay`` is the load-time composition site.
  - Replay honesty: re-resolving a recorded provenance with a MISSING or
    DIFFERING overlay fails LOUDLY, naming the hash mismatch — never a silent
    re-bind to a different model.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from pydantic import ValidationError

from steel_onslaught.contracts.pilot import ModelSOLlmPilotParams, ModelSOPilotSpec
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOPilotOverlay,
    ModelSOResolvedPilotRecord,
    PilotOverlayError,
    PilotProvenanceMismatchError,
    compose,
    load_overlay,
    overlay_content_hash,
    spec_content_hash,
    verify_pilot_provenance,
)
from steel_onslaught.contracts.pilot_registry import (
    PilotResolutionError,
    PilotSpecRegistry,
)

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _llm_base_spec(*, provider: str = "stub") -> ModelSOPilotSpec:
    return ModelSOPilotSpec.model_validate(
        {
            "id": "pilot.llm.berserker",
            "display_name": "LLM Berserker (Stub)",
            "archetype": "llm",
            "lineage": {"parent": "pilot.template.llm"},
            "parameters": {"persona": "berserker", "provider": provider},
        }
    )


def _overlay(
    *, target: str = "pilot.llm.berserker", provider: str = "glm-5.2"
) -> dict[str, object]:
    return {"target": target, "parameters": {"provider": provider}}


# ---------------------------------------------------------------------------
# compose — pure merge + re-validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_compose_swaps_provider_and_keeps_base_identity() -> None:
    base = _llm_base_spec(provider="stub")
    composed = compose(base, _overlay(provider="glm-5.2"))
    assert isinstance(composed, ModelSOPilotSpec)
    assert composed.id == base.id
    assert composed.display_name == base.display_name
    assert composed.archetype == base.archetype
    assert composed.lineage == base.lineage
    assert isinstance(composed.parameters, ModelSOLlmPilotParams)
    assert composed.parameters.provider == "glm-5.2"
    assert composed.parameters.persona == "berserker"
    # Pure: the base spec is untouched (frozen anyway, but prove it).
    assert isinstance(base.parameters, ModelSOLlmPilotParams)
    assert base.parameters.provider == "stub"


@pytest.mark.unit
def test_compose_accepts_typed_overlay_model() -> None:
    base = _llm_base_spec()
    overlay = ModelSOPilotOverlay.model_validate(_overlay(provider="deepseek"))
    composed = compose(base, overlay)
    assert isinstance(composed.parameters, ModelSOLlmPilotParams)
    assert composed.parameters.provider == "deepseek"


@pytest.mark.unit
def test_compose_rejects_target_mismatch() -> None:
    base = _llm_base_spec()
    with pytest.raises(PilotOverlayError, match="overlay_target_mismatch"):
        compose(base, _overlay(target="pilot.llm.sniper"))


@pytest.mark.unit
def test_overlay_is_minimal_pure_data_no_identity_duplication() -> None:
    """id / display_name / lineage / archetype come from the base — an overlay
    that duplicates them is rejected outright (``extra="forbid"``)."""
    for forbidden_key in ("id", "display_name", "lineage", "archetype", "kind"):
        raw = _overlay()
        raw[forbidden_key] = "anything"
        with pytest.raises(ValidationError):
            ModelSOPilotOverlay.model_validate(raw)


@pytest.mark.unit
def test_compose_rejects_out_of_surface_parameter() -> None:
    """temperature is persona-owned and OUT of overlay reach — the merged dict
    re-validates through ModelSOLlmPilotParams (extra=forbid) and fails fast."""
    base = _llm_base_spec()
    with pytest.raises(ValidationError):
        compose(base, {"target": base.id, "parameters": {"temperature": 0.1}})


@pytest.mark.unit
def test_compose_rejects_invalid_parameter_value() -> None:
    """An overlay can never produce an invalid spec: provider has min_length=1."""
    base = _llm_base_spec()
    with pytest.raises(ValidationError):
        compose(base, {"target": base.id, "parameters": {"provider": ""}})


@pytest.mark.unit
def test_overlay_requires_nonempty_parameters() -> None:
    with pytest.raises(ValidationError):
        ModelSOPilotOverlay.model_validate({"target": "pilot.llm.berserker", "parameters": {}})


# ---------------------------------------------------------------------------
# load_overlay — YAML file form
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_load_overlay_reads_minimal_yaml(tmp_path: Path) -> None:
    path = tmp_path / "glm.yaml"
    path.write_text(yaml.safe_dump(_overlay(provider="glm-5.2")), encoding="utf-8")
    overlay = load_overlay(path)
    assert overlay.target == "pilot.llm.berserker"
    assert overlay.parameters == {"provider": "glm-5.2"}


# ---------------------------------------------------------------------------
# content hashes — deterministic, canonical
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_spec_content_hash_is_deterministic_64_hex() -> None:
    one = spec_content_hash(_llm_base_spec())
    two = spec_content_hash(_llm_base_spec())
    assert one == two
    assert _HEX64.match(one)


@pytest.mark.unit
def test_spec_content_hash_changes_with_content() -> None:
    assert spec_content_hash(_llm_base_spec(provider="stub")) != spec_content_hash(
        _llm_base_spec(provider="glm-5.2")
    )


@pytest.mark.unit
def test_overlay_content_hash_is_deterministic_and_content_addressed() -> None:
    a1 = overlay_content_hash(ModelSOPilotOverlay.model_validate(_overlay(provider="glm-5.2")))
    a2 = overlay_content_hash(ModelSOPilotOverlay.model_validate(_overlay(provider="glm-5.2")))
    b = overlay_content_hash(ModelSOPilotOverlay.model_validate(_overlay(provider="deepseek")))
    assert a1 == a2
    assert a1 != b
    assert _HEX64.match(a1)


# ---------------------------------------------------------------------------
# PilotSpecRegistry.resolve_overlay — load-time composition site
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_resolve_overlay_composes_against_registered_base() -> None:
    registry = PilotSpecRegistry.load()
    overlay = ModelSOPilotOverlay.model_validate(_overlay(provider="glm-5.2"))
    composed = registry.resolve_overlay(overlay)
    assert composed.id == "pilot.llm.berserker"
    assert isinstance(composed.parameters, ModelSOLlmPilotParams)
    assert composed.parameters.provider == "glm-5.2"


@pytest.mark.unit
def test_registry_resolve_overlay_unknown_target_fails_fast() -> None:
    registry = PilotSpecRegistry.load()
    overlay = ModelSOPilotOverlay.model_validate(
        {"target": "pilot.llm.does_not_exist", "parameters": {"provider": "glm-5.2"}}
    )
    with pytest.raises(PilotResolutionError, match="unknown_overlay_target"):
        registry.resolve_overlay(overlay)


# ---------------------------------------------------------------------------
# Provenance record models
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolved_pilot_record_round_trips() -> None:
    base = _llm_base_spec()
    overlay = ModelSOPilotOverlay.model_validate(_overlay())
    record = ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id=base.id,
        pilot_spec_hash=spec_content_hash(compose(base, overlay)),
        overlays=(
            ModelSOAppliedOverlay(overlay_id="glm", overlay_hash=overlay_content_hash(overlay)),
        ),
    )
    restored = ModelSOResolvedPilotRecord.model_validate(record.model_dump(mode="json"))
    assert restored == record


@pytest.mark.unit
def test_record_rejects_malformed_hash() -> None:
    with pytest.raises(ValidationError):
        ModelSOResolvedPilotRecord(
            mech_id="mech.a.01",
            pilot_spec_id="pilot.llm.berserker",
            pilot_spec_hash="not-a-hash",
            overlays=(),
        )


# ---------------------------------------------------------------------------
# Replay honesty — verify_pilot_provenance
# ---------------------------------------------------------------------------


def _recorded_provenance() -> tuple[
    ModelSOResolvedPilotRecord, ModelSOPilotOverlay, PilotSpecRegistry
]:
    registry = PilotSpecRegistry.load()
    overlay = ModelSOPilotOverlay.model_validate(_overlay(provider="glm-5.2"))
    composed = registry.resolve_overlay(overlay)
    record = ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id=overlay.target,
        pilot_spec_hash=spec_content_hash(composed),
        overlays=(
            ModelSOAppliedOverlay(overlay_id="glm", overlay_hash=overlay_content_hash(overlay)),
        ),
    )
    return record, overlay, registry


@pytest.mark.unit
def test_verify_provenance_round_trip_succeeds() -> None:
    record, overlay, registry = _recorded_provenance()
    spec = verify_pilot_provenance(record, registry=registry, overlays={"glm": overlay})
    assert spec_content_hash(spec) == record.pilot_spec_hash


@pytest.mark.unit
def test_verify_provenance_missing_overlay_fails_loudly() -> None:
    """Direction 1: the recorded overlay is MISSING at re-resolution time."""
    record, _overlay_model, registry = _recorded_provenance()
    with pytest.raises(PilotProvenanceMismatchError, match="missing_overlay") as exc:
        verify_pilot_provenance(record, registry=registry, overlays={})
    # The error names the recorded hash so the operator can locate the overlay.
    assert record.overlays[0].overlay_hash in str(exc.value)
    assert "glm" in str(exc.value)


@pytest.mark.unit
def test_verify_provenance_differing_overlay_fails_loudly() -> None:
    """Direction 2: an overlay with the same id but DIFFERENT content must never
    silently re-bind a different model — the error names both hashes."""
    record, _overlay_model, registry = _recorded_provenance()
    impostor = ModelSOPilotOverlay.model_validate(_overlay(provider="deepseek"))
    with pytest.raises(PilotProvenanceMismatchError, match="overlay_hash_mismatch") as exc:
        verify_pilot_provenance(record, registry=registry, overlays={"glm": impostor})
    message = str(exc.value)
    assert record.overlays[0].overlay_hash in message
    assert overlay_content_hash(impostor) in message


@pytest.mark.unit
def test_verify_provenance_missing_base_spec_fails_loudly() -> None:
    record, overlay, _registry = _recorded_provenance()
    empty_registry = PilotSpecRegistry(specs={})
    with pytest.raises(PilotProvenanceMismatchError, match="missing_pilot_spec"):
        verify_pilot_provenance(record, registry=empty_registry, overlays={"glm": overlay})


@pytest.mark.unit
def test_verify_provenance_differing_base_spec_fails_loudly() -> None:
    """The base spec drifted since recording → final composed hash mismatch."""
    record, overlay, _registry = _recorded_provenance()
    drifted = _llm_base_spec().model_copy(
        update={"display_name": "LLM Berserker (renamed since recording)"}
    )
    registry = PilotSpecRegistry(specs={drifted.id: drifted})
    with pytest.raises(PilotProvenanceMismatchError, match="pilot_spec_hash_mismatch") as exc:
        verify_pilot_provenance(record, registry=registry, overlays={"glm": overlay})
    assert record.pilot_spec_hash in str(exc.value)
