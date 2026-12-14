"""The 5v5 match inputs that influence the shared referee and pressure recovery."""

from typing import Any, Self

from pydantic import field_serializer, model_validator

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Budget, Contract

from .model_steel_overlay import DEFAULT_RECOVERY, ModelSteelOverlay, RecoveryOrder
from .model_steel_visibility import ModelSteelVisibility


class ModelSteelManifestRequest(Contract):
    initial: rules.State
    roles: FrozenMapping[str]
    kits: FrozenMapping[str]
    capacitor: Budget
    support_radius: Budget
    support_regen: Budget
    # Pure resolution can also be run on validated orders without a cockpit.
    visibility: ModelSteelVisibility | None = None
    recovery: RecoveryOrder = DEFAULT_RECOVERY
    overlays: tuple[ModelSteelOverlay, ...] = ()

    @model_validator(mode="after")
    def _check_roster(self) -> Self:
        if self.initial.number != 1 or self.initial.winner is not None:
            raise ValueError("The sealed match must begin at an open first round.")
        if self.initial.squad_size != 5 or set(self.roles) != set(self.initial.tank_ids):
            raise ValueError("A role is required for each unit in the 5v5 roster.")
        if self.visibility and set(self.visibility.cloak) != set(self.roles):
            raise ValueError("The visibility roster differs from the match roster.")
        for side in rules.TEAMS:
            roles = {role for unit, role in self.roles.items() if rules.team_of(unit) == side}
            if roles != {"Hunter", "Brawler", "Keeper", "Support", "Scout"}:
                raise ValueError("Each side needs one unit of each role.")
        if set(self.kits) != set(rules.TEAMS) or not set(self.kits.values()) <= {
            "Capacitor",
            "Radar",
            "Plating",
        }:
            raise ValueError("Each side needs one recognized kit.")
        return self

    @field_serializer("initial")
    def _snapshot(self, state: rules.State) -> dict[str, Any]:
        # The legacy journal elides defaults. Keep them explicit in new match manifests.
        snapshot = state.model_dump(mode="json")
        snapshot.update(
            size=state.size,
            round_limit=state.round_limit,
            tuning=state.tuning.model_dump(mode="json"),
        )
        snapshot["tuning"]["terrain"]["wall_grid"] = state.tuning.terrain.wall_grid
        return snapshot
