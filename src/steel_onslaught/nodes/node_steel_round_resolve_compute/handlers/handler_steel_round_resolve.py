"""Apply the shared round rules and ordered recovery in one pure computation."""

from steel_onslaught.v2 import rules as duel
from steel_onslaught.v2 import squad_rules as rules

from ..models.model_steel_round_request import (
    ModelSteelRoundRequest,
)


class HandlerSteelRoundResolve:
    def handle(self, request: ModelSteelRoundRequest) -> rules.Round:
        base = rules.resolve_round(request.state, request.orders)
        if base.winner is not None:
            return base

        manifest = request.manifest
        living = base.state.living
        tanks = dict(base.state.tanks)
        events = list(base.events)
        # The manifest assigns exactly one Support per team. Hold permits movement.
        helpers = {
            rules.team_of(k): k
            for k in living
            if manifest.roles[k] == "Support" and base.orders[k].action == "Hold"
        }
        # Preserve unit order even when an overlay changes which bonus gets credit.
        for target in living:
            side = rules.team_of(target)
            tank = tanks[target]
            pressure = tank.pressure
            for kind in manifest.recovery:
                if kind == "capacitor":
                    if manifest.kits[side] != "Capacitor":
                        continue
                    source, grant = target, manifest.capacitor
                else:
                    helper = helpers.get(side)
                    if helper is None or helper == target:
                        continue
                    if (
                        duel._distance(tanks[helper].position, tank.position)
                        > manifest.support_radius
                    ):
                        continue
                    source, grant = helper, manifest.support_regen
                amount = min(base.state.tuning.max_pressure - pressure, grant)
                if amount:
                    pressure += amount
                    events.append(
                        rules.Event(
                            kind=kind,
                            tank_id=source,
                            target=target,
                            amount=amount,
                            reason="pressure",
                        )
                    )
            if pressure != tank.pressure:
                tanks[target] = tank.evolve(update={"pressure": pressure})

        state = base.state.evolve(update={"tanks": tanks})
        return base.evolve(update={"state": state, "events": tuple(events)})
