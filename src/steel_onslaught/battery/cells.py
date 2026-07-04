"""Deterministic battery cell identity + outstanding-set computation (§3).

Cell identity IS the match id: ``match.{experiment_id}.{arm_id}.{seed}.{side}``
— this replaces the ``so run`` ulid mint for battery cells only, so the ledger
itself records which cell every event belongs to. Completion is tracked FROM
THE LEDGER, gated on ``MATCH_SCORED`` (never ``MATCH_STARTED``): an
interrupted cell must be re-included by the next invocation, never silently
counted as done.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from steel_onslaught.contracts.experiment import (
    SO_BATTERY_SIDES,
    ModelSOBatteryExperiment,
    expanded_seeds,
)
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger


class ModelSOBatteryCell(BaseModel):
    """One pre-registered (arm, seed, side) match cell."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment_id: str = Field(min_length=1)
    arm_id: str = Field(min_length=1)
    seed: int = Field(ge=0)
    side: str = Field(pattern=r"^[ab]$")

    @property
    def match_id(self) -> str:
        """The deterministic cell identity — no ulid, no randomness."""
        return f"match.{self.experiment_id}.{self.arm_id}.{self.seed}.{self.side}"

    @property
    def subject_mech_id(self) -> str:
        """The mech the arm's subject configuration pilots in this cell.

        side ``a``: subject (loadout_a + overlay_refs[0]) sits in seat A;
        side ``b``: seats are swapped, so the subject sits in seat B.
        """
        return f"mech.{self.side}.01"

    @property
    def subject_player_id(self) -> str:
        return f"player.{self.side}"


def battery_universe(experiment: ModelSOBatteryExperiment) -> tuple[ModelSOBatteryCell, ...]:
    """Every pre-registered cell, in deterministic run order.

    Order: contract arm order, then seed order (as expanded from the
    contract), then side ``a`` before side ``b``.
    """
    seeds = expanded_seeds(experiment)
    return tuple(
        ModelSOBatteryCell(
            experiment_id=experiment.experiment_id, arm_id=arm.arm_id, seed=seed, side=side
        )
        for arm in experiment.arms
        for seed in seeds
        for side in SO_BATTERY_SIDES
    )


def scored_cell_match_ids(ledger: SQLiteLedger, experiment: ModelSOBatteryExperiment) -> set[str]:
    """Match ids of this experiment's cells with a terminal ``MATCH_SCORED``.

    Reads the shared ledger (the only completion record — no side tracking
    file that could drift) and intersects with the pre-registered universe.
    """
    universe_ids = {cell.match_id for cell in battery_universe(experiment)}
    scored = set(ledger.read_match_ids(event_type=SOEventType.MATCH_SCORED))
    return universe_ids & scored


def outstanding_cells(
    experiment: ModelSOBatteryExperiment, scored_match_ids: set[str]
) -> tuple[ModelSOBatteryCell, ...]:
    """``(arms x seeds x sides)`` minus terminally-scored cells (§3).

    Gated on MATCH_SCORED membership only: a cell whose ``MATCH_STARTED`` was
    recorded but never scored (interruption) is OUTSTANDING and re-included.
    """
    return tuple(
        cell for cell in battery_universe(experiment) if cell.match_id not in scored_match_ids
    )


__all__ = [
    "ModelSOBatteryCell",
    "battery_universe",
    "outstanding_cells",
    "scored_cell_match_ids",
]
