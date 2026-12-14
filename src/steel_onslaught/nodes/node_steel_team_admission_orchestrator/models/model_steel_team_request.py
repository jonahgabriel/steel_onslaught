"""The authenticated seat and its frozen menus come from the host."""

from pydantic import field_serializer

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Contract
from steel_onslaught.v2.squad_workflow.models import Key

from .model_steel_team_command import ModelSteelTeamCommand


class ModelSteelTeamRequest(Contract):
    command: ModelSteelTeamCommand
    match_id: Key
    turn: rules.RoundNumber
    observation_id: Key
    side: rules.Team
    menus: FrozenMapping[FrozenMapping[rules.Order]]
    state: rules.State

    @field_serializer("menus")
    def _menus(
        self, value: FrozenMapping[FrozenMapping[rules.Order]]
    ) -> dict[str, dict[str, rules.Order]]:
        return {unit: dict(options) for unit, options in value.items()}
