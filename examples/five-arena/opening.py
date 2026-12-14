"""Adapt 5v5 trial inputs to the packaged opening compute contract."""

from collections.abc import Mapping

import cover
import draft

from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_manifest_request,
)
from steel_onslaught.nodes.node_steel_opening_compute.handlers.handler_steel_opening import (
    HandlerSteelOpening,
)
from steel_onslaught.nodes.node_steel_opening_compute.models.model_steel_opening_draw import (
    ModelSteelOpeningDraw,
)
from steel_onslaught.nodes.node_steel_opening_compute.models.model_steel_opening_profile import (
    ModelSteelOpeningProfile,
)
from steel_onslaught.nodes.node_steel_opening_compute.models.model_steel_opening_request import (
    ModelSteelOpeningRequest,
)
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.bindings import bind

# The trial runner owns scheduling and private team memory. Every individual
# draw already includes its actual terrain style and seed.
_RUNNER_FIELDS = {"seeds", "matchSeeds", "terrain", "mapSeed", "mapSeeds", "memory"}


def profile(config=None):
    """Return the frozen gameplay settings, excluding scheduling and private memory."""
    if isinstance(config, ModelSteelOpeningProfile):
        return config
    source = draft.CFG if config is None else config
    if not isinstance(source, Mapping):
        raise ValueError("Expected a 5v5 league document.")
    return ModelSteelOpeningProfile.model_validate(
        {k: v for k, v in source.items() if k not in _RUNNER_FIELDS}
    )


def _resolve(profile, draw, kits, overlays, combat):
    roster = ModelSteelOpeningDraw.model_validate(draw)
    walls = None
    if roster.map_seed is not None:
        walls = cover.walls(
            roster.terrain, roster.map_seed, size=profile.size, relay_anchor=profile.relay_anchor
        )
    request = ModelSteelOpeningRequest(
        profile=profile,
        draw=roster,
        kits=kits,
        starts=cover.starts(profile.size),
        west_walls=walls,
        overlays=overlays,
        combat=combat,
    )
    handler = bind(
        HandlerSteelOpening,
        ModelSteelOpeningRequest,
        model_steel_manifest_request.ModelSteelManifestRequest,
        "COMPUTE_GENERIC",
    )
    return handler.handle(request)


def validate_draw(draw, *, config=None):
    """Check the weakest available hull configuration before any shop calls."""
    league = profile(config)
    kit = next((kit for kit in league.kits if kit != "Plating"), "Plating")
    _resolve(league, draw, dict.fromkeys(rules.TEAMS, kit), (), None)


def board_for(initial):
    """Rebuild the map from the sealed state without reading league defaults."""
    board = rules.board(
        mirrored=initial.mirrored,
        size=initial.size,
        squad_size=initial.squad_size,
        tuning=initial.tuning,
        round_limit=initial.round_limit,
    )
    board["starts"] = {k: list(t.position) for k, t in initial.tanks.items()}
    return board


def resolve_opening(draw, kits, *, config=None, overlays=(), combat=None):
    request = _resolve(profile(config), draw, kits, overlays, combat)
    return board_for(request.initial), request
