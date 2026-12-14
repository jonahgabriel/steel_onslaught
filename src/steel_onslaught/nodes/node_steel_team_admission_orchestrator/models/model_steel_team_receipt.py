"""Private acknowledgment without the team's labels, orders or provider ID."""

from collections.abc import Mapping

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Contract
from steel_onslaught.v2.squad_workflow.models import Key, identity

from .model_steel_team_command import ModelSteelTeamCommand


class ModelSteelTeamReceipt(Contract):
    receipt_id: Key
    command_id: Key
    match_id: Key
    turn: rules.RoundNumber
    side: rules.Team
    observation_id: Key

    @classmethod
    def for_orders(
        cls, command: ModelSteelTeamCommand, orders: Mapping[str, rules.Order]
    ) -> "ModelSteelTeamReceipt":
        payload = {
            "command": command.model_dump(mode="json"),
            "orders": {unit: order.model_dump(mode="json") for unit, order in orders.items()},
        }
        return cls(
            receipt_id=identity("team_locked", command.match_id, payload),
            command_id=command.command_id,
            match_id=command.match_id,
            side=command.side,
            turn=command.turn,
            observation_id=command.observation_id,
        )
