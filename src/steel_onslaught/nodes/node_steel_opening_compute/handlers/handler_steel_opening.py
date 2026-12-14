"""Resolve all opening modifiers before sealing the match manifest."""

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import STANDARD, Terrain

from ...node_steel_match_manifest_compute.models.model_steel_manifest_request import (
    ModelSteelManifestRequest,
)
from ...node_steel_match_manifest_compute.models.model_steel_visibility import ModelSteelVisibility
from ..models.model_steel_opening_request import ModelSteelOpeningRequest


class HandlerSteelOpening:
    def handle(self, request: ModelSteelOpeningRequest) -> ModelSteelManifestRequest:
        profile, draw = request.profile, request.draw
        terrain = Terrain(relay_anchor=profile.relay_anchor)
        if request.west_walls is not None:
            terrain = terrain.evolve(
                update={"wall_grid": profile.size, "west_walls": request.west_walls}
            )
        tuning = STANDARD.evolve(
            update={
                "terrain": terrain,
                "score_target": profile.target,
                "max_hull": STANDARD.max_hull + profile.armor,
            }
        )
        if request.combat is not None:
            tuning = tuning.evolve(update={"combat": request.combat})
        guilds = {
            side: rules.GuildOverlay(version="squad-guild.v1", guild=team.guild, tier=team.tier)
            for side, team in draw.teams.items()
        }
        units = {k: draw.teams[rules.team_of(k)].units[k] for k in rules.tank_ids(5)}
        state = rules.initial_state(
            {k: u.loadout for k, u in units.items()},
            guilds=guilds,
            size=profile.size,
            squad_size=5,
            tuning=tuning,
            round_limit=profile.round_limit,
        )
        tanks = {}
        for k, unit in units.items():
            side = rules.team_of(k)
            cell = request.starts[unit.role]
            if side == "blue":
                cell = rules.rotate(cell, size=state.size)
            tank = state.tanks[k]
            hull = tank.hull
            if request.kits[side] != "Plating":
                hull -= profile.armor
            if unit.role == "Scout":
                hull -= profile.scout_cost
            if hull < 1:
                raise ValueError("Build leaves no hull")
            tanks[k] = tank.evolve(update={"position": cell, "hull": hull})
        return ModelSteelManifestRequest(
            initial=state.evolve(update={"tanks": tanks}),
            roles={k: u.role for k, u in units.items()},
            kits=request.kits,
            visibility=ModelSteelVisibility(
                seed=draw.seed,
                cloak={k: u.cloak for k, u in units.items()},
                sight=profile.sight,
                scout_extra=profile.scout_extra,
                break_range=profile.break_range,
                radar_radius=profile.radar_radius,
            ),
            capacitor=profile.capacitor,
            support_radius=profile.support_radius,
            support_regen=profile.support_regen,
            overlays=request.overlays,
        )
