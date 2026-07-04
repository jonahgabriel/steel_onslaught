"""Pilot-spec overlay composition + resolved-contract provenance — W-C.

Design authority: ``docs/plans/2026-07-03-frontier-provider-matrix.md`` §2/§5.

**Selection is an OVERLAY, not a file explosion.** An overlay is a MINIMAL
pure-data patch — ``{target: <base spec id>, parameters: {provider: ...}}`` —
composed onto a base pilot spec at load time (``PilotSpecRegistry
.resolve_overlay``), never scattered across call sites. Composition is the
pure function :func:`compose`: it merges the overlay's ``parameters`` onto the
base's and re-validates the merged dict through the existing frozen
``ModelSOPilotSpec``/parameter models, so an overlay can never produce an
invalid spec (fail-fast). For the LLM archetype the entire mutable surface is
``parameters.provider`` (``ModelSOLlmPilotParams`` = persona + provider,
``extra="forbid"``); ``temperature`` stays persona-owned and OUT of overlay
reach — an overlay naming it fails validation.

**Provenance** (``MATCH_STARTED`` §5): every seat whose pilot resolves from a
spec records a :class:`ModelSOResolvedPilotRecord` — the resolved spec's
content hash plus each applied overlay's id/hash — so a replayed ledger can
never silently re-fold with a different model binding.
:func:`verify_pilot_provenance` is the replay-honesty check: re-resolving a
recorded binding against an environment whose overlay is MISSING or DIFFERING
raises :class:`PilotProvenanceMismatchError` naming the hash mismatch.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from steel_onslaught.contracts.pilot import ModelSOPilotSpec, PilotId

if TYPE_CHECKING:
    from collections.abc import Mapping

    from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry

# Content hashes are bare sha256 hex — the format precedent set by
# ``llm/experiment.py`` (factor_subset_hash / routing_overlay_hash).
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

# Exemplar pack ids (exemplar-cross-pollination §3). The pattern lives HERE —
# not in contracts/exemplar.py — because :class:`ModelSOAppliedExemplarPack`
# below is part of the MATCH_STARTED provenance record and exemplar.py imports
# this module (one-direction dependency, no cycle).
EXEMPLAR_PACK_ID_PATTERN = r"^pack\.[a-z0-9_]+\.[a-z0-9_]+$"

ExemplarPackId = Annotated[str, StringConstraints(pattern=EXEMPLAR_PACK_ID_PATTERN)]


class PilotOverlayError(ValueError):
    """An overlay cannot be composed onto its base spec (target mismatch,
    malformed file). Validation failures of the MERGED spec surface as the
    contract models' own ``ValidationError`` — the same fail-fast the base
    load already enforces."""


class PilotProvenanceMismatchError(ValueError):
    """A recorded pilot binding cannot be honestly re-resolved: the base spec
    or an applied overlay is missing or differs from the recorded content
    hash. Raised LOUDLY so a replay never silently re-binds a different
    model."""


class ModelSOPilotOverlay(BaseModel):
    """One overlay file: a minimal pure-data patch onto a base pilot spec.

    Deliberately NOT a pilot spec: no ``id``/``display_name``/``lineage``/
    ``archetype`` duplication (``extra="forbid"`` rejects them) — identity
    comes from the base named by ``target``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    target: PilotId = Field(description="Spec id of the base pilot this overlay patches")
    parameters: dict[str, Any] = Field(
        min_length=1,
        description="Field patch merged onto the base spec's parameters "
        "(validated against the base archetype's frozen params model)",
    )


class ModelSOAppliedOverlay(BaseModel):
    """Provenance of one applied overlay: its ref id + content hash."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    overlay_id: str = Field(min_length=1, description="Human ref (the overlay file's stem)")
    overlay_hash: Sha256Hex = Field(description="sha256 of the overlay's canonical JSON")


class ModelSOAppliedExemplarPack(BaseModel):
    """Provenance of one exemplar pack a seat's pilot consumed (exemplar doc §4.1).

    Recorded on ``MATCH_STARTED`` so an exemplar-fed match is never confusable
    with a clean one. Carries the SOURCE attribution fields verbatim (dispatch
    decision (c)): a result can be traced to "sniper learning from berserker"
    from the ledger alone, without re-resolving the pack contract.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    pack_id: ExemplarPackId
    content_hash: Sha256Hex = Field(description="sha256 of the pack's extracted content")
    source_pilot_kind: str = Field(min_length=1, description="Provenance: llm|human|heuristic")
    source_model_id: str | None = Field(
        default=None, description="Source model id (None for non-model sources, e.g. human)"
    )
    source_persona_id: str | None = Field(
        default=None, description="Source persona id (None when the source had no persona)"
    )


class ModelSOResolvedPilotRecord(BaseModel):
    """Per-seat resolved pilot-spec provenance recorded on ``MATCH_STARTED``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mech_id: str = Field(min_length=1)
    pilot_spec_id: PilotId
    pilot_spec_hash: Sha256Hex = Field(
        description="sha256 of the RESOLVED (post-composition) spec's canonical JSON"
    )
    overlays: tuple[ModelSOAppliedOverlay, ...] = Field(
        default=(), description="Applied overlays in application order (empty = base spec as-is)"
    )
    # Additive, optional (exemplar cross-pollination Phase 0): the exemplar
    # packs this seat's pilot consumed, with content hashes + source
    # attribution. Pre-exemplar ledgers carry none and keep folding/verifying.
    exemplar_packs: tuple[ModelSOAppliedExemplarPack, ...] = Field(
        default=(),
        description="Exemplar packs injected into this seat's prompt (empty = clean match)",
    )


def _canonical_json_hash(data: dict[str, Any]) -> str:
    """sha256 hex of the canonical (sorted-keys, compact) JSON form."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def spec_content_hash(spec: ModelSOPilotSpec) -> str:
    """Content hash of a (resolved) pilot spec — canonical JSON, sha256 hex."""
    return _canonical_json_hash(spec.model_dump(mode="json"))


def overlay_content_hash(overlay: ModelSOPilotOverlay) -> str:
    """Content hash of an overlay — canonical JSON, sha256 hex."""
    return _canonical_json_hash(overlay.model_dump(mode="json"))


def load_overlay(path: Path) -> ModelSOPilotOverlay:
    """Load and validate one overlay YAML (minimal pure data, fail-fast)."""
    return ModelSOPilotOverlay.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def compose(
    base: ModelSOPilotSpec, overlay: dict[str, Any] | ModelSOPilotOverlay
) -> ModelSOPilotSpec:
    """Pure composition: merge *overlay*'s parameter patch onto *base*.

    The merged dict re-validates through the frozen ``ModelSOPilotSpec`` (and
    therefore the archetype's own params model, ``extra="forbid"``), so an
    overlay can never produce an invalid spec: an out-of-surface key
    (``temperature``) or out-of-bounds value fails LOUDLY here, at load time.
    """
    validated = (
        overlay
        if isinstance(overlay, ModelSOPilotOverlay)
        else ModelSOPilotOverlay.model_validate(overlay)
    )
    if validated.target != base.id:
        raise PilotOverlayError(
            f"overlay_target_mismatch: overlay targets {validated.target!r} but was "
            f"composed onto base spec {base.id!r}"
        )
    merged = base.model_dump(mode="json")
    merged["parameters"] = {**merged["parameters"], **validated.parameters}
    return ModelSOPilotSpec.model_validate(merged)


def verify_pilot_provenance(
    record: ModelSOResolvedPilotRecord,
    *,
    registry: PilotSpecRegistry,
    overlays: Mapping[str, ModelSOPilotOverlay],
) -> ModelSOPilotSpec:
    """Replay honesty: re-resolve *record* and prove the binding is unchanged.

    Re-resolves the recorded base spec from *registry*, re-applies each
    recorded overlay from *overlays* (keyed by ``overlay_id``), and compares
    content hashes at every step. Any MISSING or DIFFERING input raises
    :class:`PilotProvenanceMismatchError` naming the recorded (and, where
    applicable, re-resolved) hash — a replay must never silently re-bind a
    different model. Returns the verified resolved spec.
    """
    spec = registry.get(record.pilot_spec_id)
    if spec is None:
        raise PilotProvenanceMismatchError(
            f"missing_pilot_spec: ledger records pilot_spec_id {record.pilot_spec_id!r} "
            f"(resolved pilot_spec_hash {record.pilot_spec_hash}) but the registry has "
            f"no such spec; refusing to re-fold against a different binding"
        )
    for applied in record.overlays:
        overlay = overlays.get(applied.overlay_id)
        if overlay is None:
            raise PilotProvenanceMismatchError(
                f"missing_overlay: ledger records overlay {applied.overlay_id!r} "
                f"(overlay_hash {applied.overlay_hash}) but no overlay with that id "
                f"was supplied; refusing to re-fold without the recorded overlay"
            )
        resolved_hash = overlay_content_hash(overlay)
        if resolved_hash != applied.overlay_hash:
            raise PilotProvenanceMismatchError(
                f"overlay_hash_mismatch: overlay {applied.overlay_id!r} recorded hash "
                f"{applied.overlay_hash} but re-resolved to {resolved_hash}; the overlay "
                f"content drifted since recording — refusing to silently re-bind"
            )
        spec = compose(spec, overlay)
    final_hash = spec_content_hash(spec)
    if final_hash != record.pilot_spec_hash:
        raise PilotProvenanceMismatchError(
            f"pilot_spec_hash_mismatch: ledger records resolved pilot_spec_hash "
            f"{record.pilot_spec_hash} for {record.pilot_spec_id!r} but re-resolution "
            f"produced {final_hash}; the base spec drifted since recording — refusing "
            f"to silently re-bind"
        )
    return spec


__all__ = [
    "EXEMPLAR_PACK_ID_PATTERN",
    "ExemplarPackId",
    "ModelSOAppliedExemplarPack",
    "ModelSOAppliedOverlay",
    "ModelSOPilotOverlay",
    "ModelSOResolvedPilotRecord",
    "PilotOverlayError",
    "PilotProvenanceMismatchError",
    "Sha256Hex",
    "compose",
    "load_overlay",
    "overlay_content_hash",
    "spec_content_hash",
    "verify_pilot_provenance",
]
