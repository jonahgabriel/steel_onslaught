"""Compile once at match creation, before starting the pilot event loop."""

import asyncio
from uuid import UUID

from omnibase_core.models.contracts.model_workflow_step import ModelWorkflowStep
from omnibase_core.models.contracts.subcontracts.model_workflow_definition import (
    ModelWorkflowDefinition,
)
from omnibase_core.utils.util_workflow_executor import (
    get_execution_order,
    validate_workflow_definition,
)

from ..models.model_steel_manifest_request import ModelSteelManifestRequest
from ..models.model_steel_match_manifest import ModelSteelMatchManifest
from ..rules.rule_steel_recovery import recovery_plan


def _checked_order(steps: list[ModelWorkflowStep]) -> list[UUID]:
    version = {"major": 1, "minor": 0, "patch": 0}
    workflow = ModelWorkflowDefinition.model_validate(
        {
            "version": version,
            "workflow_metadata": {
                "version": version,
                "workflow_name": "steel_recovery",
                "workflow_version": version,
                "description": "Apply recovery in priority order for each surviving unit.",
                "execution_mode": "sequential",
            },
            "execution_graph": {"version": version, "nodes": []},
        }
    )
    # Core's ordering helper alone permits references to nonexistent steps.
    errors = asyncio.run(validate_workflow_definition(workflow, steps))
    if errors:
        raise ValueError("; ".join(errors))
    return get_execution_order(steps)


class HandlerSteelMatchManifest:
    def handle(self, request: ModelSteelManifestRequest) -> ModelSteelMatchManifest:
        resolved, steps, source, behavior = recovery_plan(request)
        if _checked_order(steps) != [step.step_id for step in steps]:
            raise ValueError("Recovery execution order differs from the declared priority.")
        return ModelSteelMatchManifest(
            request=request,
            source_hash=source,
            behavior_hash=behavior,
            recovery=resolved.recovery,
            capacitor=resolved.capacitor,
            support_radius=resolved.support_radius,
            support_regen=resolved.support_regen,
        )
