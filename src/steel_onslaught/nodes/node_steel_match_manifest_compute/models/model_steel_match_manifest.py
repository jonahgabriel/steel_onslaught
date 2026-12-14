"""Sealed recovery plan and original sources for independent verification."""

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import Field

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Budget, Contract

from ..rules.rule_steel_recovery import recovery_plan
from .model_steel_manifest_request import ModelSteelManifestRequest
from .model_steel_overlay import RecoveryOrder

type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ModelSteelMatchManifest(Contract):
    version: Literal["steel-match.v1"] = "steel-match.v1"
    request: ModelSteelManifestRequest
    source_hash: Digest
    behavior_hash: Digest
    capacitor: Budget
    support_radius: Budget
    support_regen: Budget
    recovery: RecoveryOrder

    def model_post_init(self, context: object) -> None:
        # Validate at the wire boundary, including standalone compute requests.
        # Already-validated nested instances skip this on each subsequent order.
        resolved, _, source, behavior = recovery_plan(self.request)
        if (
            source != self.source_hash
            or behavior != self.behavior_hash
            or self.capacitor != resolved.capacitor
            or self.support_radius != resolved.support_radius
            or self.support_regen != resolved.support_regen
            or self.recovery != resolved.recovery
        ):
            raise ValueError("The sealed manifest differs from its ordered inputs.")

    @property
    def initial(self) -> rules.State:
        return self.request.initial

    @property
    def roles(self) -> Mapping[str, str]:
        return self.request.roles

    @property
    def kits(self) -> Mapping[str, str]:
        return self.request.kits
