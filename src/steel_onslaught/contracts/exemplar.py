"""Exemplar pack contracts — exemplar cross-pollination Phase 0.

Design authority: ``docs/plans/2026-07-03-exemplar-cross-pollination-design.md``
§§2-4. An **exemplar pack is data, not code**: a committed YAML under
``contracts_data/exemplars/`` naming ledger-slice references (``match_id`` +
explicit event-id list), source provenance (``pilot_kind``/``model_id``/
``persona_id``), an explicit ``lineage`` ancestry field, the materialized
extracted content, and a ``content_hash`` over that content.

Two non-negotiables (design §4) are enforced mechanically, not doctrinally:

1. **Replay honesty** — ``MATCH_STARTED`` records applied pack ids +
   content hashes per seat (``ModelSOAppliedExemplarPack`` on the resolved
   pilot record); :func:`verify_exemplar_provenance` is the replay-honesty
   check, the exact sibling of ``verify_pilot_provenance``: a recorded pack
   that is MISSING or whose content hash DIFFERS at re-resolution raises
   :class:`ExemplarProvenanceMismatchError` loudly — a replay never silently
   re-folds with different (or absent) exemplar content.

2. **No silent feedback loops** — pool curation is an explicit promotion step
   (``so exemplar-curate``); the lineage guard lives in
   ``llm/exemplars.py::verify_pack_lineage`` (it needs the ledger events) and
   REFUSES a pack whose slices point at an exemplar-fed match unless that
   ancestry is declared in the pack's ``lineage`` field.

The pure extraction compute (``(ledger events, slice refs) -> formatted
text``) lives in ``llm/exemplars.py`` under the source-scan purity gates; this
module owns the contract models and the file/registry I/O.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator

from steel_onslaught.contracts.pilot_overlay import (
    ExemplarPackId,
    ModelSOAppliedExemplarPack,
    ModelSOResolvedPilotRecord,
    Sha256Hex,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

DEFAULT_EXEMPLARS_DIR = Path(__file__).parent.parent.parent.parent / ("contracts_data/exemplars")


class ExemplarProjection(StrEnum):
    """Which channel of a decision trace a pack materializes (Phase-1 ablation).

    The Phase-0 direction asymmetry (a local model absorbed a frontier trace's
    ACTION mix; a frontier model tracked a local trace's NARRATED doctrine, not
    its actions) implies rationale text and the action distribution are
    *separable transfer channels*. A projection redacts one channel at
    extraction time so a variant pack isolates the other:

    - ``FULL`` — the whole decision line (action + params + confidence + `` ::
      rationale``). The default; byte-identical to the pre-Phase-1 extractor,
      so every pack curated before this field existed re-verifies unchanged.
    - ``ACTION_ONLY`` — action + params + confidence, rationale text dropped
      (the action distribution with no prose).
    - ``RATIONALE_ONLY`` — the narrated rationale, action/params/confidence
      dropped (the doctrine prose with no action distribution).

    The projection is a deterministic function of the extraction, applied at
    curation AND re-applied at ``verify_pack_extraction`` time, so a projected
    pack still self-checks against its source ledger — it is NOT a hand-edit.
    Match-outcome lines (``VICTORY_DECLARED``) are channel-neutral (neither
    action-mix nor rationale) and are carried IDENTICALLY under every
    projection, so the won/lost signal never confounds the action-vs-rationale
    contrast.
    """

    FULL = "full"
    ACTION_ONLY = "action_only"
    RATIONALE_ONLY = "rationale_only"


class ExemplarPackIntegrityError(ValueError):
    """A pack's content does not match its declared ``content_hash``, or its
    slice references cannot be honestly re-extracted (missing event, drifted
    content, unsupported event type). Raised LOUDLY — a pack whose hash does
    not match its re-extracted content must never inject silently."""


class ExemplarProvenanceMismatchError(ValueError):
    """A recorded exemplar binding cannot be honestly re-resolved: a pack the
    ledger records as active is missing or its content hash differs. The
    exemplar sibling of ``PilotProvenanceMismatchError``."""


class ExemplarLineageError(ValueError):
    """A pack's slices reference an exemplar-fed match whose active packs are
    not declared in the pack's ``lineage`` ancestry field (design §4.2 — the
    no-silent-feedback-loop guard), or lineage cannot be verified."""


class ExemplarResolutionError(ValueError):
    """An exemplar ref/registry lookup failed (unknown ref, duplicate id)."""


class ModelSOExemplarProvenance(BaseModel):
    """Source attribution for a pack (design §2's provenance filter columns)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pilot_kind: str = Field(min_length=1, description="llm|human|heuristic")
    model_id: str | None = Field(
        default=None, description="Source model id (None for non-model sources)"
    )
    persona_id: str | None = Field(
        default=None, description="Source persona id (None when the source had no persona)"
    )


class ModelSOExemplarSliceRef(BaseModel):
    """One ledger slice: a match + the explicit event ids the pack extracts.

    ``event_ids`` order is the extraction order authority (explicit in the
    contract, deterministic — curation writes them in canonical ledger order).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    match_id: str = Field(min_length=1)
    event_ids: tuple[str, ...] = Field(min_length=1)


class ModelSOExemplarPack(BaseModel):
    """Exemplar pack contract — ``contracts_data/exemplars/*.yaml`` (design §3).

    ``content`` is the materialized extraction (so injection needs no source
    ledger at match time); ``content_hash`` is sha256 over it, self-checked at
    validation. Full ledger re-extraction verification lives in
    ``llm/exemplars.py::verify_pack_extraction``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["0.1.0"] = "0.1.0"
    kind: Literal["steel_onslaught.exemplar_pack"] = "steel_onslaught.exemplar_pack"

    pack_id: ExemplarPackId
    display_name: str = Field(min_length=1)
    provenance: ModelSOExemplarProvenance
    projection: ExemplarProjection = Field(
        default=ExemplarProjection.FULL,
        description="Which decision channel ``content`` materializes (Phase-1 "
        "ablation). Defaults to FULL so pre-Phase-1 packs load and hash "
        "unchanged; a redacted projection is re-applied at re-extraction so "
        "the pack still self-checks against its ledger.",
    )
    slices: tuple[ModelSOExemplarSliceRef, ...] = Field(min_length=1)
    lineage: tuple[ExemplarPackId, ...] = Field(
        default=(),
        description="Ancestry: packs the source match(es) consumed. A contract "
        "field, never ledger archaeology (design §4.2). Empty = clean sources.",
    )
    content: str = Field(min_length=1, description="Materialized extraction (prompt-injected)")
    content_hash: Sha256Hex = Field(description="sha256 hex over ``content``")

    @model_validator(mode="after")
    def _content_hash_matches(self) -> ModelSOExemplarPack:
        actual = exemplar_content_hash(self.content)
        if actual != self.content_hash:
            raise ExemplarPackIntegrityError(
                f"content_hash_mismatch: pack {self.pack_id!r} declares content_hash "
                f"{self.content_hash} but its content hashes to {actual}; the pack "
                f"content was tampered with or hand-edited — refusing to load"
            )
        return self


def exemplar_content_hash(content: str) -> str:
    """sha256 hex over the extracted exemplar text (the pack identity)."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def applied_exemplar_record(pack: ModelSOExemplarPack) -> ModelSOAppliedExemplarPack:
    """The MATCH_STARTED provenance row for one applied pack (single site)."""
    return ModelSOAppliedExemplarPack(
        pack_id=pack.pack_id,
        content_hash=pack.content_hash,
        source_pilot_kind=pack.provenance.pilot_kind,
        source_model_id=pack.provenance.model_id,
        source_persona_id=pack.provenance.persona_id,
    )


def load_exemplar_pack(path: Path) -> ModelSOExemplarPack:
    """Load + validate one pack YAML (content-hash self-check, fail-fast)."""
    return ModelSOExemplarPack.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def resolve_exemplar_ref(ref: str, *, exemplars_dir: Path | None = None) -> ModelSOExemplarPack:
    """Resolve one exemplar ref to a validated pack.

    A ref is either a YAML file path or a bare name looked up as
    ``<exemplars_dir>/<name>.yaml`` (default: ``contracts_data/exemplars``) —
    the exact mechanics of ``pilot_registry.resolve_overlay_ref``. The
    ``pack_id`` INSIDE the file is the identity recorded on MATCH_STARTED.
    """
    directory = exemplars_dir if exemplars_dir is not None else DEFAULT_EXEMPLARS_DIR
    path = Path(ref)
    if not path.is_file():
        named = directory / f"{ref}.yaml"
        if not named.is_file():
            raise ExemplarResolutionError(
                f"exemplar ref {ref!r} is neither an existing YAML file nor a named pack at {named}"
            )
        path = named
    return load_exemplar_pack(path)


class ExemplarPackRegistry:
    """Index of shipped exemplar packs, keyed by ``pack_id``."""

    def __init__(self, packs: dict[str, ModelSOExemplarPack]) -> None:
        self._packs = dict(packs)

    @classmethod
    def load(cls, exemplars_dir: Path | None = None) -> ExemplarPackRegistry:
        """Scan *exemplars_dir* (default ``contracts_data/exemplars/``)."""
        data_dir = exemplars_dir if exemplars_dir is not None else DEFAULT_EXEMPLARS_DIR
        packs: dict[str, ModelSOExemplarPack] = {}
        if data_dir.is_dir():
            for path in sorted(data_dir.glob("*.yaml")):
                pack = load_exemplar_pack(path)
                if pack.pack_id in packs:
                    raise ExemplarResolutionError(
                        f"duplicate_pack_id: {pack.pack_id!r} declared more than once "
                        f"under {data_dir}"
                    )
                packs[pack.pack_id] = pack
        return cls(packs)

    def get(self, pack_id: str) -> ModelSOExemplarPack | None:
        """Return the registered pack for *pack_id*, or None."""
        return self._packs.get(pack_id)

    def as_dict(self) -> dict[str, ModelSOExemplarPack]:
        """Return a copy of the ``pack_id`` -> pack map (verification input)."""
        return dict(self._packs)


def verify_exemplar_provenance(
    record: ModelSOResolvedPilotRecord,
    *,
    packs: Mapping[str, ModelSOExemplarPack],
) -> tuple[ModelSOExemplarPack, ...]:
    """Replay honesty: re-resolve *record*'s exemplar packs, prove them unchanged.

    The exemplar sibling of ``verify_pilot_provenance``: every pack the ledger
    records as active must be supplied (keyed by ``pack_id``) with an IDENTICAL
    content hash. A MISSING or DIFFERING pack raises
    :class:`ExemplarProvenanceMismatchError` naming the recorded (and, where
    applicable, re-resolved) hash — a replay must never silently re-fold with
    different or absent exemplar content. Returns the verified packs in
    recorded order; a record with no exemplar packs verifies trivially.
    """
    verified: list[ModelSOExemplarPack] = []
    for applied in record.exemplar_packs:
        pack = packs.get(applied.pack_id)
        if pack is None:
            raise ExemplarProvenanceMismatchError(
                f"missing_exemplar_pack: ledger records exemplar pack "
                f"{applied.pack_id!r} (content_hash {applied.content_hash}) for seat "
                f"{record.mech_id!r} but no pack with that id was supplied; refusing "
                f"to re-fold without the recorded exemplar content"
            )
        if pack.content_hash != applied.content_hash:
            raise ExemplarProvenanceMismatchError(
                f"exemplar_pack_hash_mismatch: pack {applied.pack_id!r} recorded hash "
                f"{applied.content_hash} but re-resolved to {pack.content_hash}; the "
                f"pack content drifted since recording — refusing to silently re-bind"
            )
        verified.append(pack)
    return tuple(verified)


__all__ = [
    "DEFAULT_EXEMPLARS_DIR",
    "ExemplarLineageError",
    "ExemplarPackIntegrityError",
    "ExemplarPackRegistry",
    "ExemplarProjection",
    "ExemplarProvenanceMismatchError",
    "ExemplarResolutionError",
    "ModelSOExemplarPack",
    "ModelSOExemplarProvenance",
    "ModelSOExemplarSliceRef",
    "applied_exemplar_record",
    "exemplar_content_hash",
    "load_exemplar_pack",
    "resolve_exemplar_ref",
    "verify_exemplar_provenance",
]
