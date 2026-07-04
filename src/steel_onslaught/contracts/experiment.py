"""Battery experiment contract — W-D (battery-statsig design §2).

An experiment is pure, git-committed data: ``contracts_data/experiments/
<experiment_id>.yaml``. Pre-registration is the honesty mechanism — arms,
seeds, target_n / stopping rule, and the per-arm call budget are all fixed in
the committed file *before* the first match runs. The EXACT seed set must be
readable from the contract: either an explicit list or a
``{seed_range_start, seed_range_count}`` pair expanded deterministically —
never derived at runtime from a master seed (contrast
``llm/experiment.py::derive_experiment_seeds``, which is the right shape for a
tuner sweep and the wrong shape here).

Amending an experiment that has completed cells recorded against it is a NEW
experiment id/revision, never an edit — enforced mechanically by
``battery/registration.py`` against the shared ledger.

Naming note (design §2): this module's "arm" (``ModelSOBatteryArm`` — a full
match configuration: loadout pair + provider overlay refs + card flag) is a
DIFFERENT concept from ``llm/context_arms.py::ContextArm`` (the prompt-context
factor swept by ``so learn-experiment``). The types are deliberately distinct.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# Experiment/arm id tokens embed into the deterministic cell match_id
# ``match.{experiment_id}.{arm_id}.{seed}.{side}`` — dots are the separator,
# so id tokens must not contain them.
ExperimentToken = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$")]

DEFAULT_EXPERIMENTS_DIR = Path(__file__).parent.parent.parent.parent / (
    "contracts_data/experiments"
)

# Both sides of the side-swap pairing rule; cells per arm = len(seeds) * 2.
SO_BATTERY_SIDES: tuple[str, str] = ("a", "b")


class SOBatteryMetric(StrEnum):
    """Projections the stats layer computes for this experiment (design §4)."""

    WIN_RATE_CI = "win_rate_ci"
    ARM_VS_ARM_DECISIVENESS = "arm_vs_arm_decisiveness"
    ACTION_CATEGORY_DIVERGENCE = "action_category_divergence"
    ENGAGEMENT_RANGE_PROFILE = "engagement_range_profile"


class SOBatteryStopReason(StrEnum):
    """Why an arm has the n it has — reported, never silently truncated (§4)."""

    TARGET_N_REACHED = "target_n_reached"
    STOPPING_RULE_MET = "stopping_rule_met"
    OPERATOR_ABORT = "operator_abort"
    BUDGET_EXHAUSTED = "budget_exhausted"


class ModelSOSeedRange(BaseModel):
    """Deterministic seed expansion: ``range(start, start + count)``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    seed_range_start: int = Field(ge=0)
    seed_range_count: int = Field(ge=1)


class ModelSOBatteryStoppingRule(BaseModel):
    """Precision-based early stop: enough decisive cells AND a tight-enough CI.

    Met when an arm's decisive n is at least ``min_decisive_n`` and its Wilson
    95% CI half-width is at most ``max_ci_half_width``. Precision-based
    stopping is pre-registered in the contract, so it is not a peeking rule.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    min_decisive_n: int = Field(ge=1)
    max_ci_half_width: float = Field(gt=0.0, le=0.5)


class ModelSOBatteryArm(BaseModel):
    """One full match configuration (design §2) — NOT an ``llm.ContextArm``.

    The arm's *subject* is the ``loadout_a_ref`` configuration (plus
    ``overlay_refs[0]`` when present); win rates are reported for the subject.
    ``overlay_refs`` bind positionally to the loadouts: ref 0 overlays the
    pilot of ``loadout_a_ref``, ref 1 overlays ``loadout_b_ref`` — and the
    overlay travels WITH its loadout when the pairing rule swaps seats.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm_id: ExperimentToken
    loadout_a_ref: str = Field(min_length=1)
    loadout_b_ref: str = Field(min_length=1)
    overlay_refs: tuple[str, ...] = Field(default=(), max_length=2)
    cards_enabled: bool = False
    exemplar_refs: tuple[str, ...] = Field(
        default=(),
        description="Exemplar-pack refs injected into the SUBJECT seat's prompt "
        "(Phase-1 first-class binding). ONLY valid at ``schema_version >= 2``; a "
        "v1 experiment must leave this empty (the binding lived in the driver's "
        "pre-registered table before this field existed). Packs resolve against "
        "``contracts_data/exemplars/`` and travel WITH the subject configuration "
        "through the side-swap, exactly like ``overlay_refs``.",
    )


class ModelSOBatteryExperiment(BaseModel):
    """The pre-registered battery: fixed before the first match runs (§2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1, 2] = Field(
        default=1,
        description="Contract schema version. v1 (default, implicit for every "
        "pre-Phase-1 contract) has NO exemplar surface — its content hash is "
        "computed over the v1 field set ONLY, so every hash registered before "
        "this field existed re-validates byte-identically. v2 adds first-class "
        "per-arm ``exemplar_refs`` to the hashed surface. The hashed surface is "
        "GROWN by a new version, never edited in place.",
    )
    experiment_id: ExperimentToken
    arms: tuple[ModelSOBatteryArm, ...] = Field(min_length=1)
    seed_battery: tuple[Annotated[int, Field(ge=0)], ...] | ModelSOSeedRange
    pairing_rule: Literal["seed_matched_side_swap"] = "seed_matched_side_swap"
    target_n: int | None = Field(
        default=None,
        ge=1,
        description="Completed-cell target per arm; None = the full battery (len(seeds) * 2 sides)",
    )
    stopping_rule: ModelSOBatteryStoppingRule | None = None
    metrics: tuple[SOBatteryMetric, ...] = Field(min_length=1)
    max_calls_per_arm: int | None = Field(
        default=None,
        ge=1,
        description="LLM-call budget per arm (design §5); the runner refuses "
        "new cells once spent and reports budget_exhausted",
    )
    max_ticks: int = Field(default=200, ge=1)
    arena_ref: str = Field(default="open_field", min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> ModelSOBatteryExperiment:
        arm_ids = [arm.arm_id for arm in self.arms]
        duplicates = sorted({arm_id for arm_id in arm_ids if arm_ids.count(arm_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate arm_ids in experiment: {duplicates}")
        seeds = _expand_seed_battery(self.seed_battery)
        if not seeds:
            raise ValueError("seed_battery must expand to at least one seed")
        seed_duplicates = sorted({seed for seed in seeds if seeds.count(seed) > 1})
        if seed_duplicates:
            raise ValueError(f"duplicate seeds in seed_battery: {seed_duplicates}")
        full_battery = len(seeds) * len(SO_BATTERY_SIDES)
        if self.target_n is not None and self.target_n > full_battery:
            raise ValueError(
                f"target_n ({self.target_n}) exceeds the pre-registered battery size "
                f"({full_battery} = {len(seeds)} seeds x {len(SO_BATTERY_SIDES)} sides); "
                "register more seeds under a NEW experiment id instead"
            )
        if self.schema_version < 2:
            declaring = [arm.arm_id for arm in self.arms if arm.exemplar_refs]
            if declaring:
                raise ValueError(
                    f"exemplar_refs_require_schema_v2: arms {declaring} declare "
                    "exemplar_refs but the experiment is schema_version 1; the exemplar "
                    "surface is a v2 addition — set schema_version: 2 (a v1 hash never "
                    "included the exemplar surface, so growing it in place would break "
                    "pre-registration)"
                )
        return self


def _expand_seed_battery(
    seed_battery: tuple[int, ...] | ModelSOSeedRange,
) -> tuple[int, ...]:
    if isinstance(seed_battery, ModelSOSeedRange):
        start = seed_battery.seed_range_start
        return tuple(range(start, start + seed_battery.seed_range_count))
    return seed_battery


def expanded_seeds(experiment: ModelSOBatteryExperiment) -> tuple[int, ...]:
    """The exact pre-registered seed set, in contract order (deterministic)."""
    return _expand_seed_battery(experiment.seed_battery)


def effective_target_n(experiment: ModelSOBatteryExperiment) -> int:
    """Per-arm completed-cell target: explicit ``target_n`` or the full battery."""
    if experiment.target_n is not None:
        return experiment.target_n
    return len(expanded_seeds(experiment)) * len(SO_BATTERY_SIDES)


def experiment_content_hash(experiment: ModelSOBatteryExperiment) -> str:
    """sha256 hex of the contract's canonical JSON — the amendment-guard identity.

    Same canonical form as ``contracts/pilot_overlay.py`` content hashes, with
    ONE version-gated rule: the hashed surface is grown by a new schema version,
    never edited in place. A ``schema_version == 1`` contract hashes over the v1
    field set ONLY — the ``schema_version`` marker and every arm's Phase-1
    ``exemplar_refs`` are excluded from the canonical form — so every hash
    registered before those fields existed re-validates byte-identically. A
    ``schema_version >= 2`` contract includes the full surface.
    """
    data = experiment.model_dump(mode="json")
    if experiment.schema_version == 1:
        data.pop("schema_version", None)
        for arm in data.get("arms", []):
            arm.pop("exemplar_refs", None)
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_experiment(path: Path) -> ModelSOBatteryExperiment:
    """Load and validate one experiment contract YAML (fail-fast)."""
    return ModelSOBatteryExperiment.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


__all__ = [
    "DEFAULT_EXPERIMENTS_DIR",
    "SO_BATTERY_SIDES",
    "ExperimentToken",
    "ModelSOBatteryArm",
    "ModelSOBatteryExperiment",
    "ModelSOBatteryStoppingRule",
    "ModelSOSeedRange",
    "SOBatteryMetric",
    "SOBatteryStopReason",
    "effective_target_n",
    "expanded_seeds",
    "experiment_content_hash",
    "load_experiment",
]
