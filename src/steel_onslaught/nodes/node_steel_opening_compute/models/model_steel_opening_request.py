"""Frozen opening data. Map generation remains outside the compute node."""

from typing import Self

from pydantic import model_validator

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Contract

from ...node_steel_match_manifest_compute.models.model_steel_overlay import ModelSteelOverlay
from ...node_steel_round_resolve_compute.models.model_steel_combat import ModelSteelCombat
from .model_steel_opening_draw import ModelSteelOpeningDraw
from .model_steel_opening_profile import Kit, ModelSteelOpeningProfile


class ModelSteelOpeningRequest(Contract):
    profile: ModelSteelOpeningProfile
    draw: ModelSteelOpeningDraw
    kits: FrozenMapping[Kit]
    starts: FrozenMapping[rules.Cell]
    west_walls: tuple[rules.Cell, ...] | None = None
    overlays: tuple[ModelSteelOverlay, ...] = ()
    combat: ModelSteelCombat | None = None

    @model_validator(mode="after")
    def _matches_league(self) -> Self:
        if (self.draw.terrain == "classic") != (self.west_walls is None):
            raise ValueError("Only generated maps must supply native obstacles.")
        if set(self.kits) != set(rules.TEAMS):
            raise ValueError("Both squads must choose an upgrade.")
        if set(self.starts) != set(self.profile.roles):
            raise ValueError("Supply one starting cell per league role.")
        for side, team in self.draw.teams.items():
            if {unit.role for unit in team.units.values()} != set(self.profile.roles):
                raise ValueError("Each squad must field every league role once.")
            if sorted(team.kits) != sorted(self.profile.kits) or self.kits[side] not in team.kits:
                raise ValueError("Invalid equipment for this league.")
        return self
