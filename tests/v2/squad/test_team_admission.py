"""Atomic admission of a captain's complete, private set of pilot choices."""

import pytest
from pydantic import ValidationError

from steel_onslaught.nodes.node_steel_team_admission_orchestrator.handlers import (
    handler_steel_team_admission as admission,
)
from steel_onslaught.nodes.node_steel_team_admission_orchestrator.models import (
    model_steel_team_command as commands,
)
from steel_onslaught.nodes.node_steel_team_admission_orchestrator.models import (
    model_steel_team_lock as locks,
)
from steel_onslaught.nodes.node_steel_team_admission_orchestrator.models import (
    model_steel_team_request as requests,
)
from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.squad_workflow.bindings import bind

pytestmark = pytest.mark.unit


def _request() -> requests.ModelSteelTeamRequest:
    state = rules.initial_state(squad_size=5)
    menus = {
        unit: {"wait": rules.Order(action="Hold", path=())}
        for unit in state.living
        if rules.team_of(unit) == "blue"
    }
    command = commands.ModelSteelTeamCommand(
        match_id="match",
        observation_id="revision",
        side="blue",
        turn=1,
        command_id="order",
        call_id="call",
        labels=dict.fromkeys(reversed(menus), "wait"),
    )
    return requests.ModelSteelTeamRequest(
        command=command,
        match_id="match",
        side="blue",
        turn=1,
        observation_id="revision",
        menus=menus,
        state=state,
    )


def test_bound_handler_seals_orders_and_returns_a_private_stable_receipt() -> None:
    admit = bind(
        admission.HandlerSteelTeamAdmission,
        requests.ModelSteelTeamRequest,
        locks.ModelSteelTeamLock,
        "ORCHESTRATOR_GENERIC",
    ).handle
    request = _request()
    wire = request.model_dump_json()
    lock = admit(requests.ModelSteelTeamRequest.model_validate_json(wire))
    assert list(lock.orders) == list(request.menus)
    assert set(lock.receipt.model_dump()) == {
        "match_id",
        "observation_id",
        "side",
        "turn",
        "command_id",
        "receipt_id",
    }
    assert locks.ModelSteelTeamLock.model_validate_json(lock.model_dump_json()) == lock
    reordered = request.command.evolve(update={"labels": dict.fromkeys(request.menus, "wait")})
    assert admit(request.evolve(update={"command": reordered})).receipt == lock.receipt
    changed_call = request.command.evolve(update={"call_id": "other"})
    assert admit(request.evolve(update={"command": changed_call})).receipt != lock.receipt

    changed = lock.model_dump(mode="json")
    changed["orders"]["blue-1"] = {"action": "Attack", "path": [], "target": "red-1"}
    with pytest.raises(ValidationError, match="receipt"):
        locks.ModelSteelTeamLock.model_validate(changed)


@pytest.mark.parametrize(
    "changes",
    [
        {"side": "red"},
        {"match_id": "different"},
        {"turn": 2},
        {"observation_id": "previous"},
        {"labels": {}},
        {"labels": {"red-1": "wait"}},
    ],
)
def test_admission_checks_the_authenticated_snapshot(changes: dict[str, object]) -> None:
    request = _request()
    command = request.command.evolve(update=changes)
    with pytest.raises(ValueError):
        admission.HandlerSteelTeamAdmission().handle(request.evolve(update={"command": command}))


def test_command_rejects_coercion_and_undeclared_fields() -> None:
    command = _request().command
    invalid: tuple[dict[str, object], ...] = (
        {"turn": True},
        {"turn": "1"},
        {"labels": {"blue-1": b"wait"}},
        {"menus": {}},
    )
    for change in invalid:
        with pytest.raises(ValidationError):
            command.evolve(update=change)


def test_bad_fifth_choice_or_corrupt_menu_rejects_the_entire_submission() -> None:
    admit = admission.HandlerSteelTeamAdmission().handle
    request = _request()
    labels = {**request.command.labels, "blue-5": "unknown"}
    with pytest.raises(ValueError, match="outside menu"):
        admit(request.evolve(update={"command": request.command.evolve(update={"labels": labels})}))
    bad_order = rules.Order(action="Attack", target="blue-1", path=())
    menus = {**request.menus, "blue-5": {"wait": bad_order}}
    with pytest.raises(ValueError, match="living enemy"):
        admit(request.evolve(update={"menus": menus}))
    assert len(admit(request).orders) == 5


def test_admission_uses_only_living_allies_after_a_casualty() -> None:
    request = _request()
    tanks = dict(request.state.tanks)
    tanks["blue-5"] = tanks["blue-5"].evolve(update={"hull": 0})
    state = request.state.evolve(update={"tanks": tanks})
    admit = admission.HandlerSteelTeamAdmission().handle
    with pytest.raises(ValueError, match="every active"):
        admit(request.evolve(update={"state": state}))
    menus = {k: v for k, v in request.menus.items() if k in state.living}
    command = request.command.evolve(update={"labels": dict.fromkeys(menus, "wait")})
    lock = admit(request.evolve(update={"state": state, "command": command, "menus": menus}))
    assert list(lock.orders) == list(menus)
