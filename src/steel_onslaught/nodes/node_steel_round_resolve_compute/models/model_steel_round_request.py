"""A frozen round bound to its original roster, map and rules."""

from typing import Self

from pydantic import ConfigDict, model_validator

from steel_onslaught.immutable import FrozenMapping, ModelFrozenValidated
from steel_onslaught.v2 import squad_rules as rules

from ...node_steel_match_manifest_compute.models.model_steel_match_manifest import (
    ModelSteelMatchManifest,
)


class ModelSteelRoundRequest(ModelFrozenValidated):
    model_config = ConfigDict(frozen=True, extra="forbid")

    manifest: ModelSteelMatchManifest
    state: rules.State
    orders: FrozenMapping[rules.Order]

    @model_validator(mode="after")
    def _bound_to_manifest(self) -> Self:
        initial, state = self.manifest.initial, self.state
        if (
            state.tank_ids != initial.tank_ids
            or state.size != initial.size
            or state.mirrored != initial.mirrored
            or state.round_limit != initial.round_limit
            or state.tuning != initial.tuning
            or state.guilds != initial.guilds
            or any(state.tanks[k].loadout != initial.tanks[k].loadout for k in initial.tank_ids)
        ):
            raise ValueError("Round roster, arena or rules differ from the sealed manifest.")
        if state.number == 1 and state != initial:
            raise ValueError("Opening state differs from the sealed manifest.")
        return self
