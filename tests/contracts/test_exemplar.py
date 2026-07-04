"""Tests for exemplar pack contracts — exemplar cross-pollination Phase 0.

Design authority: docs/plans/2026-07-03-exemplar-cross-pollination-design.md
§§3-4.

Contract under test:
  - ``ModelSOExemplarPack`` is committed pure data with a ``content_hash``
    SELF-CHECK: a pack whose content does not hash to its declared
    ``content_hash`` fails validation loudly (tampered/hand-edited packs never
    load).
  - ``lineage`` is a first-class contract field (ancestry is declared, never
    reconstructed from ledger archaeology).
  - ``verify_exemplar_provenance`` is the replay-honesty sibling of
    ``verify_pilot_provenance``: a recorded pack that is MISSING or whose
    content hash DIFFERS at re-resolution raises loudly, naming the hashes.
  - Registry/ref resolution mirrors the overlay mechanics (file path or named
    YAML under ``contracts_data/exemplars/``), fail-fast on unknown refs and
    duplicate pack ids.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from pydantic import ValidationError

from steel_onslaught.contracts.exemplar import (
    ExemplarPackRegistry,
    ExemplarProvenanceMismatchError,
    ExemplarResolutionError,
    ModelSOExemplarPack,
    applied_exemplar_record,
    exemplar_content_hash,
    load_exemplar_pack,
    resolve_exemplar_ref,
    verify_exemplar_provenance,
)
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedExemplarPack,
    ModelSOResolvedPilotRecord,
)

_CONTENT = (
    "match match.test.0001:\n"
    "tick 1: move(direction=toward_enemy) confidence=0.9 :: Close the gap.\n"
    "outcome: winner=player.a (last_mech_standing)"
)


def _pack_dict(
    *,
    pack_id: str = "pack.glm.berserker_test",
    content: str = _CONTENT,
    content_hash: str | None = None,
    lineage: list[str] | None = None,
) -> dict[str, object]:
    return {
        "pack_id": pack_id,
        "display_name": "GLM Berserker Trace (Test)",
        "provenance": {"pilot_kind": "llm", "model_id": "glm-5.2", "persona_id": "berserker"},
        "slices": [{"match_id": "match.test.0001", "event_ids": ["01EVENTAAAA", "01EVENTBBBB"]}],
        "lineage": lineage if lineage is not None else [],
        "content": content,
        "content_hash": content_hash
        if content_hash is not None
        else exemplar_content_hash(content),
    }


def _pack(**kwargs: object) -> ModelSOExemplarPack:
    return ModelSOExemplarPack.model_validate(_pack_dict(**kwargs))  # type: ignore[arg-type]


def _record(
    packs: tuple[ModelSOAppliedExemplarPack, ...] = (),
) -> ModelSOResolvedPilotRecord:
    return ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id="pilot.llm.berserker",
        pilot_spec_hash="a" * 64,
        overlays=(),
        exemplar_packs=packs,
    )


# ---------------------------------------------------------------------------
# Pack model — content-hash self-check + shape
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pack_validates_with_correct_content_hash() -> None:
    pack = _pack()
    assert pack.pack_id == "pack.glm.berserker_test"
    assert pack.content_hash == exemplar_content_hash(pack.content)
    assert pack.lineage == ()


@pytest.mark.unit
def test_pack_with_tampered_content_fails_loudly() -> None:
    """A pack whose hash does not match its content refuses to load."""
    with pytest.raises(ValidationError, match="content_hash_mismatch"):
        _pack(
            content=_CONTENT + " TAMPERED",
            content_hash=exemplar_content_hash(_CONTENT),  # hash of the ORIGINAL
        )


@pytest.mark.unit
def test_pack_with_hand_authored_hash_fails_loudly() -> None:
    with pytest.raises(ValidationError, match="content_hash_mismatch"):
        _pack(content_hash="0" * 64)


@pytest.mark.unit
def test_pack_id_pattern_is_enforced() -> None:
    with pytest.raises(ValidationError):
        _pack(pack_id="not-a-pack-id")


@pytest.mark.unit
def test_pack_rejects_unknown_fields() -> None:
    data = _pack_dict()
    data["bonus_field"] = 1
    with pytest.raises(ValidationError):
        ModelSOExemplarPack.model_validate(data)


@pytest.mark.unit
def test_lineage_is_a_contract_field_not_archaeology() -> None:
    pack = _pack(lineage=["pack.glm.ancestor_v1"])
    assert pack.lineage == ("pack.glm.ancestor_v1",)


@pytest.mark.unit
def test_applied_exemplar_record_carries_source_attribution() -> None:
    applied = applied_exemplar_record(_pack())
    assert applied.pack_id == "pack.glm.berserker_test"
    assert applied.content_hash == exemplar_content_hash(_CONTENT)
    assert applied.source_pilot_kind == "llm"
    assert applied.source_model_id == "glm-5.2"
    assert applied.source_persona_id == "berserker"


# ---------------------------------------------------------------------------
# File loading / ref resolution / registry
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_load_exemplar_pack_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "test_pack.yaml"
    path.write_text(yaml.safe_dump(_pack_dict()), encoding="utf-8")
    pack = load_exemplar_pack(path)
    assert pack == _pack()


@pytest.mark.unit
def test_resolve_exemplar_ref_by_path_and_by_name(tmp_path: Path) -> None:
    path = tmp_path / "glm_berserker_test.yaml"
    path.write_text(yaml.safe_dump(_pack_dict()), encoding="utf-8")
    by_path = resolve_exemplar_ref(str(path))
    by_name = resolve_exemplar_ref("glm_berserker_test", exemplars_dir=tmp_path)
    assert by_path == by_name == _pack()


@pytest.mark.unit
def test_resolve_unknown_ref_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(ExemplarResolutionError, match="neither an existing YAML file"):
        resolve_exemplar_ref("no_such_pack", exemplars_dir=tmp_path)


@pytest.mark.unit
def test_registry_rejects_duplicate_pack_ids(tmp_path: Path) -> None:
    (tmp_path / "one.yaml").write_text(yaml.safe_dump(_pack_dict()), encoding="utf-8")
    (tmp_path / "two.yaml").write_text(yaml.safe_dump(_pack_dict()), encoding="utf-8")
    with pytest.raises(ExemplarResolutionError, match="duplicate_pack_id"):
        ExemplarPackRegistry.load(tmp_path)


@pytest.mark.unit
def test_shipped_exemplar_packs_all_load() -> None:
    """Every committed pack under contracts_data/exemplars/ passes the
    content-hash self-check (the registry loads them all, fail-fast)."""
    registry = ExemplarPackRegistry.load()
    for pack_id, pack in registry.as_dict().items():
        assert pack.pack_id == pack_id
        assert pack.content_hash == exemplar_content_hash(pack.content)


# ---------------------------------------------------------------------------
# Replay honesty — verify_exemplar_provenance (sibling of the overlay check)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_record_without_packs_verifies_trivially() -> None:
    assert verify_exemplar_provenance(_record(), packs={}) == ()


@pytest.mark.unit
def test_recorded_pack_verifies_against_identical_pack() -> None:
    pack = _pack()
    record = _record((applied_exemplar_record(pack),))
    verified = verify_exemplar_provenance(record, packs={pack.pack_id: pack})
    assert verified == (pack,)


@pytest.mark.unit
def test_missing_pack_at_reresolution_fails_loudly() -> None:
    pack = _pack()
    record = _record((applied_exemplar_record(pack),))
    with pytest.raises(ExemplarProvenanceMismatchError, match="missing_exemplar_pack") as exc:
        verify_exemplar_provenance(record, packs={})
    assert pack.content_hash in str(exc.value)


@pytest.mark.unit
def test_differing_pack_at_reresolution_fails_loudly() -> None:
    """The pack content drifted since recording — the replay must refuse,
    naming recorded vs re-resolved hashes."""
    pack = _pack()
    drifted_content = _CONTENT + "\ntick 9: vent() confidence=0.5"
    drifted = _pack(content=drifted_content, content_hash=exemplar_content_hash(drifted_content))
    record = _record((applied_exemplar_record(pack),))
    with pytest.raises(ExemplarProvenanceMismatchError, match="exemplar_pack_hash_mismatch") as exc:
        verify_exemplar_provenance(record, packs={pack.pack_id: drifted})
    message = str(exc.value)
    assert pack.content_hash in message
    assert drifted.content_hash in message


@pytest.mark.unit
def test_pre_exemplar_record_payload_parses_with_empty_packs() -> None:
    """Pre-exemplar ledgers keep folding: a record payload WITHOUT the
    exemplar_packs field validates and defaults to ()."""
    record = ModelSOResolvedPilotRecord.model_validate(
        {
            "mech_id": "mech.a.01",
            "pilot_spec_id": "pilot.llm.berserker",
            "pilot_spec_hash": "b" * 64,
            "overlays": [],
        }
    )
    assert record.exemplar_packs == ()
    assert verify_exemplar_provenance(record, packs={}) == ()
