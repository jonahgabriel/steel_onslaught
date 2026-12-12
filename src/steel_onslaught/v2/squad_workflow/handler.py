"""Typed pure handlers reached through the Core workflow's subscriptions."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.models import (
    AdmissionResult,
    Batch,
    Decision,
    OrderLocked,
    Reason,
    RoundResolved,
    Submission,
    identity,
)

RoundCompute = Callable[[rules.State, Mapping[str, rules.Order]], rules.Round]


class AdmitOrder:
    def handle(self, request: Submission) -> Decision:
        command, state = request.command, request.state

        def reject(reason: Reason) -> Decision:
            return Decision(state=state, receipt=AdmissionResult(status="rejected", reason=reason))

        if command.match_id != request.match_id:
            return reject("wrong_match")
        if request.prior is not None:
            if request.prior.lock.payload != command:
                return reject("command_conflict")
            original = request.prior.receipt
            return Decision(
                state=state,
                receipt=AdmissionResult(
                    status="duplicate", receipt_id=original.receipt_id, resolved=original.resolved
                ),
            )
        if state.winner is not None:
            return reject("match_finished")
        if command.round != state.number:
            return reject("stale_round")
        if command.observation_id != request.observation_id:
            return reject("stale_observation")
        if command.tank_id not in state.tanks:
            return reject("unknown_tank")
        if command.tank_id not in state.living:
            return reject("tank_destroyed")
        if command.tank_id in request.pending:
            return reject("seat_locked")
        try:
            rules.validate_order(state, command.tank_id, command.order)
        except ValueError:
            return reject("invalid_order")
        parents = (command.command_id,)
        lock = OrderLocked(
            event_id=identity(
                "order_locked", request.match_id, command.model_dump(mode="json"), parents
            ),
            caused_by=parents,
            payload=command,
        )
        ready = {**request.pending, command.tank_id: lock}
        receipt = AdmissionResult(
            status="accepted", receipt_id=lock.event_id, resolved=set(ready) == set(state.living)
        )
        return Decision(state=state, receipt=receipt, lock=lock, ready=ready)


class ResolveReadyRound:
    def __init__(self, compute: RoundCompute = rules.resolve_round) -> None:
        self._compute = compute

    def handle(self, decision: Decision) -> Batch:
        lock = decision.lock
        if lock is None:
            return Batch(receipt=decision.receipt)
        if not decision.receipt.resolved:
            return Batch(receipt=decision.receipt, records=(lock,))
        ordered = [decision.ready[tank_id] for tank_id in decision.state.living]
        orders = {entry.payload.tank_id: entry.payload.order for entry in ordered}
        outcome = self._compute(decision.state, orders)
        parents = tuple(entry.event_id for entry in ordered)
        resolved = RoundResolved(
            event_id=identity(
                "round_resolved", lock.payload.match_id, outcome.model_dump(mode="json"), parents
            ),
            caused_by=parents,
            payload=outcome,
        )
        return Batch(receipt=decision.receipt, records=(lock, resolved))
