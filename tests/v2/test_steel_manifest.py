"""Manifest construction precedes the first pilot call and needs no runtime."""

from uuid import UUID

import pytest
from omnibase_core.models.contracts.model_workflow_step import ModelWorkflowStep
from pydantic import ValidationError

from steel_onslaught.nodes.node_steel_match_manifest_compute.handlers import (
    handler_steel_match_manifest as manifest,
)
from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_manifest_request as inputs,
)
from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_match_manifest as outputs,
)
from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_overlay as edits,
)
from steel_onslaught.v2 import squad_rules as rules

pytestmark = pytest.mark.unit


def _request(*overlays: edits.ModelSteelOverlay) -> inputs.ModelSteelManifestRequest:
    state = rules.initial_state(size=48, squad_size=5)
    roles = ("Hunter", "Brawler", "Keeper", "Support", "Scout")
    return inputs.ModelSteelManifestRequest(
        initial=state,
        roles=dict(zip(state.tank_ids, roles * 2, strict=True)),
        kits={"blue": "Capacitor", "red": "Radar"},
        capacitor=2,
        support_radius=4,
        support_regen=1,
        overlays=overlays,
    )


def test_ordered_edits_keep_prior_values_and_separate_sources_from_behavior() -> None:
    resolve = manifest.HandlerSteelMatchManifest().handle
    zero = edits.ModelSteelOverlay(id="zero", capacitor=0)
    boost = edits.ModelSteelOverlay(id="boost", support_regen=2)
    both = resolve(_request(zero, boost))
    assert (both.capacitor, both.support_regen, both.support_radius) == (0, 2, 4)
    swapped = resolve(_request(boost, zero))
    assert swapped.behavior_hash == both.behavior_hash
    assert swapped.source_hash != both.source_hash
    final = edits.ModelSteelOverlay(id="final", capacitor=4)
    assert (
        resolve(_request(zero, final)).behavior_hash != resolve(_request(final, zero)).behavior_hash
    )
    reverse = edits.ModelSteelOverlay(id="reverse", recovery=("support", "capacitor"))
    reversed_plan = resolve(_request(zero, boost, reverse))
    assert reversed_plan.recovery == ("support", "capacitor")
    assert reversed_plan.behavior_hash != both.behavior_hash


def test_serialized_manifest_preserves_defaults_and_rebuilds_identically() -> None:
    resolve = manifest.HandlerSteelMatchManifest().handle
    plan = resolve(_request())
    assert plan.recovery == ("capacitor", "support")
    snapshot = plan.model_dump(mode="json")["request"]["initial"]
    assert snapshot["round_limit"] == 12
    assert snapshot["tuning"]["terrain"]["wall_grid"] == 20
    restored = outputs.ModelSteelMatchManifest.model_validate_json(plan.model_dump_json())
    assert resolve(restored.request) == plan == restored
    swapped = plan.request.evolve(update={"kits": dict.fromkeys(rules.TEAMS, "Radar")})
    assert resolve(swapped).behavior_hash != plan.behavior_hash


@pytest.mark.parametrize(
    "invalid",
    [
        {"recovery": []},
        {"recovery": ["support"]},
        {"recovery": ["support", "support"]},
        {"recovery": ["first", "capacitor"]},
        {"version": "2"},
        {"capacitor": False},
        {"support_regen": -1},
        {"unknown": 1},
    ],
)
def test_reject_malformed_edits(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        edits.ModelSteelOverlay.model_validate({"id": "invalid", **invalid})


def test_reject_missing_or_ambiguous_role_and_unknown_kit() -> None:
    request = _request()
    invalid: tuple[dict[str, object], ...] = (
        {"roles": {}},
        {"roles": {**request.roles, "red-1": "Support"}},
        {"kits": {**request.kits, "blue": "Unknown"}},
    )
    for changes in invalid:
        with pytest.raises(ValidationError):
            request.evolve(update=changes)


def test_validate_graph_before_ordering() -> None:
    def step(index: int, parent: int) -> ModelWorkflowStep:
        return ModelWorkflowStep(
            step_id=UUID(int=index),
            step_name=f"step{index}",
            step_type="compute",
            correlation_id=UUID(int=index),
            depends_on=[UUID(int=parent)],
        )

    with pytest.raises(ValueError, match="non-existent"):
        manifest._checked_order([step(1, 2)])
    with pytest.raises(ValueError, match="cycle"):
        manifest._checked_order([step(1, 2), step(2, 1)])
