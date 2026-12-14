"""Fold facts without calling the referee or publishing new events."""

from dataclasses import replace
from uuid import NAMESPACE_URL, uuid5

from omnibase_core.models.dispatch.model_handler_output import ModelHandlerOutput

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.models import (
    REWIND_CARRIER,
    AdmissionResult,
    OrderLocked,
    Prior,
    RewindSpent,
    identity,
)

from ..models.model_steel_projection_request import ModelSteelProjectionRequest


class HandlerSteelMatchProjection:
    def handle(self, request: ModelSteelProjectionRequest) -> ModelHandlerOutput[None]:
        previous, facts, journal = request.previous, request.facts, request.journal
        projected = replace(previous, pending=previous.pending.copy(), prior=previous.prior.copy())
        for fact in facts:
            state = projected.state
            expected = identity(
                fact.kind, previous.match_id, fact.payload.model_dump(mode="json"), fact.caused_by
            )
            if fact.event_id != expected:
                raise ValueError("Squad journal event identity or content differs")
            if isinstance(fact, RewindSpent):
                number = fact.payload.round
                if fact.caused_by != projected.rewind_parents(number, journal):
                    raise ValueError("Rewind references the wrong journal head or checkpoint.")
                projected.fork = fact
                projected.discarded = projected.rounds[number - 1 :]
                projected.rounds = projected.rounds[: number - 1]
                projected.heads = projected.heads[: number - 1]
                projected.state = (
                    projected.rounds[-1].state if projected.rounds else journal.initial
                )
                continue
            if state.winner is not None:
                raise ValueError("Squad journal has events after the battle finished")
            if isinstance(fact, OrderLocked):
                cmd = fact.payload
                if (
                    cmd.match_id != previous.match_id
                    or cmd.round != state.number
                    or cmd.observation_id != projected.observation()
                    or cmd.command_id in projected.prior
                    or cmd.tank_id in projected.pending
                    or cmd.tank_id not in state.living
                    or fact.caused_by != (cmd.command_id,)
                ):
                    raise ValueError("Squad journal contains a misplaced or duplicate lock")
                if projected.fork and state.number == projected.fork.payload.round:
                    changed = cmd.order != projected.discarded[0].orders[cmd.tank_id]
                    if changed != (cmd.tank_id == REWIND_CARRIER):
                        raise ValueError("Only the equipped tank changes its locked order.")
                rules.validate_order(state, cmd.tank_id, cmd.order)
                projected.pending[cmd.tank_id] = fact
                projected.prior[cmd.command_id] = Prior(
                    lock=fact,
                    receipt=AdmissionResult(
                        status="accepted",
                        receipt_id=fact.event_id,
                        resolved=set(projected.pending) == set(state.living),
                    ),
                )
            else:
                if set(projected.pending) != set(state.living):
                    raise ValueError("Squad outcome is missing a living tank's lock")
                locked = [projected.pending[k] for k in state.living]
                outcome = fact.payload
                if journal.manifest is None and any(
                    event.kind in ("support", "capacitor") for event in outcome.events
                ):
                    raise ValueError("Recovery events require a 5v5 manifest.")
                if (outcome.state.size, outcome.state.mirrored) != (state.size, state.mirrored):
                    raise ValueError("Squad outcome changed the arena size or orientation")
                if outcome.state.tuning != state.tuning:
                    raise ValueError("Squad outcome changed the match ruleset.")
                if outcome.state.round_limit != state.round_limit:
                    raise ValueError("Squad outcome changed the round limit")
                if outcome.state.tank_ids != state.tank_ids:
                    raise ValueError("Squad outcome changed the roster")
                if outcome.state.guilds != state.guilds or any(
                    outcome.state.tanks[k].loadout != state.tanks[k].loadout for k in state.tank_ids
                ):
                    raise ValueError("Squad outcome changed the guild overlay or tank loadout")
                if (
                    fact.caused_by != tuple(entry.event_id for entry in locked)
                    or outcome.number != state.number
                    or outcome.orders
                    != {entry.payload.tank_id: entry.payload.order for entry in locked}
                    or outcome.state.number != state.number + int(outcome.state.winner is None)
                ):
                    raise ValueError("Squad outcome disagrees with its accepted orders")
                projected.rounds += (outcome,)
                projected.heads += (fact.event_id,)
                projected.pending.clear()
                projected.state = outcome.state
        if projected.pending and set(projected.pending) == set(projected.state.living):
            raise ValueError("Squad journal ended before the authoritative outcome")
        correlation = uuid5(NAMESPACE_URL, f"steel.match.{journal.match_id}")
        event = facts[-1].event_id if facts else projected.observation()
        return ModelHandlerOutput.for_reducer(
            input_envelope_id=uuid5(correlation, event),
            correlation_id=correlation,
            dispatch_id=uuid5(correlation, f"project.{event}"),
            handler_id="node_steel_match_projection_reducer",
            projections=(projected,),
        )
