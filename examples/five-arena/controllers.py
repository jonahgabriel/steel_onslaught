"""Controller ports for an isolated captain or one decision per living pilot."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from typing import Literal

import arena
import draft
import human
from pydantic import StrictInt

from steel_onslaught.v2.squad_workflow.models import Key, Wire, identity


class ModelSteelReply(Wire):
    version: Literal["steel-decision.v1"]
    request_id: Key
    observation_id: Key
    actor: Key
    orders: dict[Key, Key]


class ModelSteelDecision(Wire):
    version: Literal["steel-decision.v1"] = "steel-decision.v1"
    request_id: Key
    observation_id: Key
    actor: Key
    side: Literal["red", "blue"]
    turn: StrictInt
    scores: dict[str, StrictInt]
    kit: Key
    combat: str | None = None
    allies: dict[str, dict]
    sight: dict
    menus: dict[str, tuple[Key, ...]]

    def reply(self, orders):
        return ModelSteelReply(
            version=self.version,
            request_id=self.request_id,
            observation_id=self.observation_id,
            actor=self.actor,
            orders=orders,
        )


def _requests(session, observation, pending, per_pilot):
    state = session.state
    if state.winner:
        raise ValueError("Cannot request orders after a match finishes")
    hidden, views, menus = session.prepared
    for side in draft.SIDES:
        if side in pending:
            continue
        allies = {
            k: state.tanks[k].model_dump(mode="json")
            | {"role": arena.unit(session.draw, k)["role"], "cloaked": k in hidden}
            for k in menus[side]
        }
        for actor in menus[side] if per_pilot else (side,):
            seats = (actor,) if per_pilot else menus[side]
            yield ModelSteelDecision(
                request_id=identity("steel-decision.v1", observation, {"actor": actor}),
                observation_id=observation,
                actor=actor,
                side=side,
                turn=state.number,
                scores=dict(state.scores),
                kit=session.kits[side],
                combat=state.tuning.combat.brief() if state.tuning.combat else None,
                allies=allies,
                sight=views[side],
                menus={k: tuple(menus[side][k]) for k in seats},
            )


def collect_orders(session, controllers, *, per_pilot=False, pool=None):
    """Gather a single observation. The caller alone can submit the completed batch."""
    observation = session.observation_id
    pending = {side: dict(labels) for side, labels in session.locked.items()}
    requests = list(_requests(session, observation, pending, per_pilot))
    if any(req.actor not in controllers for req in requests):
        raise ValueError("Missing a living unit's controller")
    answers = {side: dict(pending.get(side, {})) for side in draft.SIDES}
    # Never give a worker an alias to the referee's view or to the menu used for validation.
    with nullcontext(pool) if pool is not None else ThreadPoolExecutor() as executor:
        jobs = [
            (req, executor.submit(controllers[req.actor], req.model_copy(deep=True)))
            for req in requests
        ]
        for req, job in jobs:
            raw = job.result()
            reply = ModelSteelReply.model_validate(
                raw.model_dump() if isinstance(raw, ModelSteelReply) else raw, strict=True
            )
            if (
                reply.request_id != req.request_id
                or reply.actor != req.actor
                or reply.observation_id != observation
            ):
                raise ValueError("Wrong seat or stale controller reply")
            if reply.orders.keys() != req.menus.keys() or any(
                reply.orders[k] not in choices for k, choices in req.menus.items()
            ):
                raise ValueError("Controller must choose one listed order per assigned unit")
            answers[req.side].update({k: reply.orders[k] for k in req.menus})
    if session.observation_id != observation or session.locked != pending:
        raise ValueError("Match advanced while waiting for controller replies")
    return answers


def recorded(labels):
    """Bind already validated recorded labels for a single seat. No provider calls."""
    choices = dict(labels)
    return lambda request: request.reply(choices)


def scripted_orders(session, *, policy="mobile", per_pilot=False, pool=None):
    """Captain mode reserves ally routes. Independent pilots choose without reservations."""
    state, draw = session.state, session.draw
    if state.winner:
        raise ValueError("Cannot request orders after a match finishes")
    menus = session.prepared[2]

    def choose(request):
        available = {k: menus[request.side][k] for k in request.menus}
        labels = human.scripted(state, draw, request.side, request.sight, available, policy=policy)
        return request.reply(labels)

    actors = state.living if per_pilot else draft.SIDES
    return collect_orders(session, dict.fromkeys(actors, choose), per_pilot=per_pilot, pool=pool)
