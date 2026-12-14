"""Derive the same ordered plan at ingress and when checking serialized manifests."""

from uuid import NAMESPACE_URL, uuid5

from omnibase_core.models.contracts.model_workflow_step import ModelWorkflowStep
from omnibase_core.utils.util_canonical_hash import compute_canonical_hash

from steel_onslaught.v2.squad_rules import RULES_VERSION

from ..models.model_steel_manifest_request import ModelSteelManifestRequest


def recovery_plan(
    request: ModelSteelManifestRequest,
) -> tuple[ModelSteelManifestRequest, list[ModelWorkflowStep], str, str]:
    resolved = request.evolve(update={"overlays": ()})
    for overlay in request.overlays:
        changes = overlay.model_dump(exclude={"id", "version"}, exclude_none=True)
        resolved = resolved.evolve(update=changes)

    steps: list[ModelWorkflowStep] = []
    for operation in resolved.recovery:
        step_id = uuid5(NAMESPACE_URL, f"steel.recovery.{operation}.v1")
        steps.append(
            ModelWorkflowStep(
                step_id=step_id,
                step_name=operation,
                step_type="compute",
                depends_on=[steps[-1].step_id] if steps else [],
                correlation_id=step_id,
            )
        )

    # Core's definition hash excludes the separately supplied steps. Seal
    # actual dependencies and the per-unit iteration order with their inputs.
    behavior = {
        "referee": RULES_VERSION,
        "recovery_policy": "per-survivor.v1",
        "unit_order": resolved.initial.tank_ids,
        "steps": [
            step.model_dump(mode="json", include={"step_name", "step_id", "depends_on"})
            for step in steps
        ],
        "values": resolved.model_dump(mode="json", exclude={"overlays"}),
    }
    return (
        resolved,
        steps,
        compute_canonical_hash(request.model_dump(mode="json")),
        compute_canonical_hash(behavior),
    )
