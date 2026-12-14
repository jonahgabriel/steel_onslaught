"""One private fact for the entire side, including the original receipt."""

from typing import Self

from pydantic import model_validator

from steel_onslaught.immutable import FrozenMapping
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_tuning import Contract

from .model_steel_team_command import ModelSteelTeamCommand
from .model_steel_team_receipt import ModelSteelTeamReceipt


class ModelSteelTeamLock(Contract):
    command: ModelSteelTeamCommand
    orders: FrozenMapping[rules.Order]
    receipt: ModelSteelTeamReceipt

    @model_validator(mode="after")
    def _same_submission(self) -> Self:
        if (
            not self.orders
            or self.orders.keys() != self.command.labels.keys()
            or any(rules.team_of(unit) != self.command.side for unit in self.orders)
        ):
            raise ValueError("Team lock does not match the submitted roster.")
        if self.receipt != ModelSteelTeamReceipt.for_orders(self.command, self.orders):
            raise ValueError("Team receipt does not match the submitted orders.")
        return self
