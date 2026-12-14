"""Prepare one team lock. Only the match writer can commit it."""

from steel_onslaught.v2 import squad_rules as rules

from ..models.model_steel_team_lock import ModelSteelTeamLock
from ..models.model_steel_team_receipt import ModelSteelTeamReceipt
from ..models.model_steel_team_request import ModelSteelTeamRequest


class HandlerSteelTeamAdmission:
    def handle(self, request: ModelSteelTeamRequest) -> ModelSteelTeamLock:
        command, state = request.command, request.state
        if command.match_id != request.match_id or command.side != request.side:
            raise ValueError("This command belongs to a different match or seat.")
        if state.winner is not None or command.turn != request.turn or request.turn != state.number:
            raise ValueError("This turn is closed.")
        if command.observation_id != request.observation_id:
            raise ValueError("Stale captain observation.")
        allies = [unit for unit in state.living if rules.team_of(unit) == request.side]
        roster = set(allies)
        if (
            state.squad_size != 5
            or request.menus.keys() != roster
            or command.labels.keys() != roster
        ):
            raise ValueError("Choose one listed order for every active unit.")

        orders = {}
        for unit in allies:
            menu = request.menus[unit]
            label = command.labels[unit]
            if label not in menu:
                raise ValueError("Order outside menu")
            order = menu[label]
            rules.validate_order(state, unit, order)
            orders[unit] = order
        return ModelSteelTeamLock(
            command=command,
            orders=orders,
            receipt=ModelSteelTeamReceipt.for_orders(command, orders),
        )
