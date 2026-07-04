"""W-D experiment contract models — battery-statsig design §2.

Pre-registration honesty boundary: arms, seeds, stopping rule, and budget are
fixed data in a committed YAML. The EXACT seed set must be readable from the
contract (explicit list or a deterministic range expansion) — never derived at
runtime from a master seed.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest
import yaml  # type: ignore[import-untyped]
from pydantic import ValidationError

from steel_onslaught.contracts.experiment import (
    DEFAULT_EXPERIMENTS_DIR,
    ModelSOBatteryArm,
    ModelSOBatteryExperiment,
    ModelSOBatteryStoppingRule,
    ModelSOSeedRange,
    SOBatteryMetric,
    effective_target_n,
    expanded_seeds,
    experiment_content_hash,
    load_experiment,
)

pytestmark = pytest.mark.unit


def _arm(arm_id: str = "arm_one", **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "arm_id": arm_id,
        "loadout_a_ref": "proof_blue_aggressive_hunter",
        "loadout_b_ref": "proof_red_predictive_ironclad",
    }
    base.update(overrides)
    return base


def _experiment(**overrides: object) -> ModelSOBatteryExperiment:
    data: dict[str, object] = {
        "experiment_id": "exp_smoke",
        "arms": [_arm("arm_one"), _arm("arm_two")],
        "seed_battery": [11, 12, 13],
        "metrics": ["win_rate_ci"],
    }
    data.update(overrides)
    return ModelSOBatteryExperiment.model_validate(data)


class TestExperimentModel:
    def test_minimal_experiment_validates(self) -> None:
        exp = _experiment()
        assert exp.experiment_id == "exp_smoke"
        assert [arm.arm_id for arm in exp.arms] == ["arm_one", "arm_two"]
        assert exp.pairing_rule == "seed_matched_side_swap"

    def test_experiment_id_rejects_dots(self) -> None:
        # match_id = match.{experiment_id}.{arm_id}.{seed}.{side} must parse
        # unambiguously, so id tokens may not contain dots.
        with pytest.raises(ValidationError):
            _experiment(experiment_id="exp.smoke")

    def test_arm_id_rejects_dots(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(arms=[_arm("arm.one")])

    def test_duplicate_arm_ids_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(arms=[_arm("same"), _arm("same")])

    def test_empty_arms_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(arms=[])

    def test_overlay_refs_max_two(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(arms=[_arm(overlay_refs=["qwen35", "glm", "deepseek"])])

    def test_metrics_must_be_known(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(metrics=["definitely_not_a_metric"])

    def test_metrics_non_empty(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(metrics=[])

    def test_all_metrics_accepted(self) -> None:
        exp = _experiment(metrics=[metric.value for metric in SOBatteryMetric])
        assert len(exp.metrics) == len(SOBatteryMetric)


class TestSeedBattery:
    def test_explicit_seed_list_reads_back_exactly(self) -> None:
        exp = _experiment(seed_battery=[7, 3, 9])
        assert expanded_seeds(exp) == (7, 3, 9)

    def test_seed_range_expands_deterministically(self) -> None:
        exp = _experiment(seed_battery={"seed_range_start": 100, "seed_range_count": 4})
        assert isinstance(exp.seed_battery, ModelSOSeedRange)
        assert expanded_seeds(exp) == (100, 101, 102, 103)

    def test_duplicate_explicit_seeds_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(seed_battery=[5, 5, 6])

    def test_empty_seed_list_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(seed_battery=[])

    def test_negative_seed_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(seed_battery=[-1, 2])


class TestTargetNAndStoppingRule:
    def test_target_n_defaults_to_full_battery(self) -> None:
        exp = _experiment(seed_battery=[1, 2, 3])
        # 3 seeds x 2 sides per arm.
        assert effective_target_n(exp) == 6

    def test_explicit_target_n_within_battery(self) -> None:
        exp = _experiment(seed_battery=[1, 2, 3], target_n=4)
        assert effective_target_n(exp) == 4

    def test_target_n_cannot_exceed_battery(self) -> None:
        # A target above the pre-registered cell count would need seeds that
        # were never registered — p-hacking by another name.
        with pytest.raises(ValidationError):
            _experiment(seed_battery=[1, 2], target_n=5)

    def test_stopping_rule_bounds(self) -> None:
        rule = ModelSOBatteryStoppingRule(min_decisive_n=10, max_ci_half_width=0.1)
        assert rule.min_decisive_n == 10
        with pytest.raises(ValidationError):
            ModelSOBatteryStoppingRule(min_decisive_n=0, max_ci_half_width=0.1)
        with pytest.raises(ValidationError):
            ModelSOBatteryStoppingRule(min_decisive_n=1, max_ci_half_width=0.0)

    def test_max_calls_per_arm_positive(self) -> None:
        with pytest.raises(ValidationError):
            _experiment(max_calls_per_arm=0)


class TestContentHashAndLoader:
    def test_content_hash_is_stable(self) -> None:
        assert experiment_content_hash(_experiment()) == experiment_content_hash(_experiment())

    def test_content_hash_changes_on_seed_amendment(self) -> None:
        base = _experiment(seed_battery=[1, 2, 3])
        amended = _experiment(seed_battery=[1, 2, 3, 4])
        assert experiment_content_hash(base) != experiment_content_hash(amended)

    def test_load_experiment_round_trip(self, tmp_path: Path) -> None:
        exp = _experiment()
        path = tmp_path / "exp_smoke.yaml"
        path.write_text(
            yaml.safe_dump(exp.model_dump(mode="json"), sort_keys=False), encoding="utf-8"
        )
        loaded = load_experiment(path)
        assert loaded == exp

    def test_default_experiments_dir_points_at_contracts_data(self) -> None:
        assert DEFAULT_EXPERIMENTS_DIR.name == "experiments"
        assert DEFAULT_EXPERIMENTS_DIR.parent.name == "contracts_data"


class TestVersionedExemplarSchema:
    """Phase-1: exemplar arms are first-class at schema_version 2, and the v1
    hashed surface is FROZEN — grown by a version, never edited in place."""

    # The exact content hashes the Phase-0 batteries registered in their ledgers
    # (docs/research/2026-07-03-exemplar-phase0-results.md §§1,3). Adding the
    # Phase-1 schema_version + exemplar_refs fields must NOT change them.
    PHASE0_HASHES: ClassVar[dict[str, str]] = {
        "exemplar_glm_to_qwen35_v1": (
            "b859e2bc02fb6ce0875723673762716df37a2903521b7765fc8f18c1a2d7c264"
        ),
        "exemplar_qwen35_to_glm_v1": (
            "422303a286a29092f206a7844b19d0deac3c6b338eb78d693f0428087d68a702"
        ),
    }

    def test_default_schema_version_is_one(self) -> None:
        assert _experiment().schema_version == 1

    def test_v1_arm_rejects_exemplar_refs(self) -> None:
        # The v1 hash never covered the exemplar surface; declaring refs at v1
        # would grow a hashed surface in place — refused.
        with pytest.raises(ValidationError, match="exemplar_refs_require_schema_v2"):
            _experiment(arms=[_arm(exemplar_refs=["pack.glm.berserker_v1"])])

    def test_v2_arm_accepts_exemplar_refs(self) -> None:
        exp = _experiment(
            schema_version=2, arms=[_arm(exemplar_refs=["pack.glm.berserker_v1"]), _arm("arm_two")]
        )
        assert exp.arms[0].exemplar_refs == ("pack.glm.berserker_v1",)
        assert exp.arms[1].exemplar_refs == ()

    def test_recorded_phase0_hashes_still_validate(self) -> None:
        # THE pre-registration invariant: every hash registered before the
        # Phase-1 fields existed must re-validate byte-identically.
        for stem, want in self.PHASE0_HASHES.items():
            exp = load_experiment(DEFAULT_EXPERIMENTS_DIR / f"{stem}.yaml")
            assert exp.schema_version == 1
            assert experiment_content_hash(exp) == want

    def test_v1_hash_ignores_the_new_fields(self) -> None:
        # A v1 experiment built with the model today must hash the SAME as the
        # canonical JSON of only its v1 fields (the frozen surface).
        import hashlib
        import json

        exp = _experiment()
        legacy = exp.model_dump(mode="json")
        legacy.pop("schema_version", None)
        for arm in legacy["arms"]:
            arm.pop("exemplar_refs", None)
        want = hashlib.sha256(
            json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        assert experiment_content_hash(exp) == want

    def test_v2_exemplar_refs_change_the_hash(self) -> None:
        # v2's first-class surface DOES enter the hash (that is the point).
        without = _experiment(schema_version=2, arms=[_arm("arm_one"), _arm("arm_two")])
        with_refs = _experiment(
            schema_version=2,
            arms=[_arm("arm_one", exemplar_refs=["pack.glm.berserker_v1"]), _arm("arm_two")],
        )
        assert experiment_content_hash(without) != experiment_content_hash(with_refs)


class TestShippedExperiments:
    def test_every_committed_experiment_contract_validates(self) -> None:
        paths = sorted(DEFAULT_EXPERIMENTS_DIR.glob("*.yaml"))
        assert paths, "at least one committed experiment contract is expected"
        for path in paths:
            exp = load_experiment(path)
            # The filename stem is the experiment's stable id (design §2).
            assert exp.experiment_id == path.stem

    def test_committed_arm_type_is_battery_specific(self) -> None:
        # Guard against reusing llm/context_arms.py::ContextArm for this
        # concept (flagged naming collision, design §2): the battery arm is
        # its own pydantic model, not an enum member of the prompt-context axis.
        import enum

        from pydantic import BaseModel

        from steel_onslaught.llm.context_arms import ContextArm

        assert issubclass(ContextArm, enum.Enum)
        assert issubclass(ModelSOBatteryArm, BaseModel)
        assert not issubclass(ModelSOBatteryArm, enum.Enum)
        assert ModelSOBatteryArm.__name__ == "ModelSOBatteryArm"
