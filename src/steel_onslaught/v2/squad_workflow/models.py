"""Wire types and serializable canonical facts for the squad workflows."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from steel_onslaught.v2 import squad_rules as rules

from ...nodes.node_steel_match_manifest_compute.models.model_steel_match_manifest import (
    ModelSteelMatchManifest,
)

Key = Annotated[str, Field(min_length=1, max_length=256)]


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OrderCommand(Wire):
    match_id: Key
    round: Annotated[StrictInt, Field(ge=1)]
    tank_id: Key
    command_id: Key
    observation_id: Key
    order: rules.Order


Reason = Literal[
    "wrong_match",
    "match_finished",
    "stale_round",
    "stale_observation",
    "unknown_tank",
    "tank_destroyed",
    "invalid_order",
    "seat_locked",
    "command_conflict",
]


class AdmissionResult(Wire):
    status: Literal["accepted", "duplicate", "rejected"]
    reason: Reason | None = None
    receipt_id: str | None = None
    resolved: bool = False


class OrderLocked(Wire):
    kind: Literal["order_locked"] = "order_locked"
    event_id: str
    caused_by: tuple[str, ...]
    payload: OrderCommand


class RoundResolved(Wire):
    kind: Literal["round_resolved"] = "round_resolved"
    event_id: str
    caused_by: tuple[str, ...]
    payload: rules.Round


REWIND_CARRIER = "red-2"


class RewindPoint(Wire):
    round: Annotated[StrictInt, Field(ge=1)]
    tank_id: Literal["red-2"] = "red-2"


class RewindSpent(Wire):
    kind: Literal["rewind_spent"] = "rewind_spent"
    event_id: str
    # The replaced head and the checkpoint immediately before the revised round.
    caused_by: tuple[str, str]
    payload: RewindPoint


Fact = Annotated[OrderLocked | RoundResolved | RewindSpent, Field(discriminator="kind")]


class Journal(Wire):
    version: Literal[1, 2]
    manifest: ModelSteelMatchManifest | None = Field(default=None, exclude_if=lambda v: v is None)
    match_id: Key
    initial: rules.State
    records: tuple[Fact, ...] = ()
    rewind_window_rounds: StrictInt = Field(default=0, ge=0, exclude_if=lambda v: v == 0)

    @model_validator(mode="after")
    def _manifest_version(self) -> Self:
        if (self.version == 2) != (self.manifest is not None):
            raise ValueError("Only version 2 journals require a match manifest.")
        if self.manifest and (self.initial != self.manifest.initial or self.rewind_window_rounds):
            raise ValueError(
                "A sealed match must start at its original state with rewind disabled."
            )
        return self


class Prior(Wire):
    lock: OrderLocked
    receipt: AdmissionResult


class Submission(Wire):
    match_id: Key
    state: rules.State
    command: OrderCommand
    observation_id: str
    pending: dict[str, OrderLocked]
    prior: Prior | None = None


class Decision(Wire):
    receipt: AdmissionResult
    state: rules.State
    lock: OrderLocked | None = None
    ready: dict[str, OrderLocked] = Field(default_factory=dict)


class Batch(Wire):
    receipt: AdmissionResult
    records: tuple[Fact, ...] = ()


def identity(
    kind: str, match_id: str, payload: dict[str, Any], parents: tuple[str, ...] = ()
) -> str:
    data = json.dumps([kind, match_id, payload, parents], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def observation_id(match_id: str, state: rules.State) -> str:
    return identity("observation", match_id, state.model_dump(mode="json"))
