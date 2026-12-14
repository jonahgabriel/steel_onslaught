"""Pressure recovery belongs to the sealed round, including who got credit."""

import pytest

from steel_onslaught.nodes.node_steel_match_manifest_compute.handlers import (
    handler_steel_match_manifest,
)
from steel_onslaught.nodes.node_steel_match_manifest_compute.models import (
    model_steel_manifest_request,
    model_steel_overlay,
)
from steel_onslaught.nodes.node_steel_round_resolve_compute.handlers import (
    handler_steel_round_resolve,
)
from steel_onslaught.nodes.node_steel_round_resolve_compute.models import (
    model_steel_round_request,
)
from steel_onslaught.v2 import squad_rules as rules

pytestmark = pytest.mark.unit


def _request(
    pressure: dict[str, int], *, reverse: bool = False
) -> model_steel_round_request.ModelSteelRoundRequest:
    initial = rules.initial_state(squad_size=5)
    roles = ("Hunter", "Keeper", "Brawler", "Support", "Scout")
    overlays: tuple[model_steel_overlay.ModelSteelOverlay, ...] = ()
    if reverse:
        overlays = (
            model_steel_overlay.ModelSteelOverlay(id="reverse", recovery=("support", "capacitor")),
        )
    manifest = handler_steel_match_manifest.HandlerSteelMatchManifest().handle(
        model_steel_manifest_request.ModelSteelManifestRequest(
            initial=initial,
            roles={f"{side}-{i}": role for side in rules.TEAMS for i, role in enumerate(roles, 1)},
            kits={"red": "Capacitor", "blue": "Radar"},
            capacitor=2,
            support_regen=1,
            support_radius=4,
            overlays=overlays,
        )
    )
    tanks = dict(initial.tanks)
    for unit, value in pressure.items():
        tanks[unit] = tanks[unit].evolve(update={"pressure": value})
    return model_steel_round_request.ModelSteelRoundRequest(
        manifest=manifest,
        state=initial.evolve(update={"number": 2, "tanks": tanks}),
        orders=dict.fromkeys(reversed(initial.living), rules.Order(path=(), action="Hold")),
    )


def test_overlay_order_determines_credit_for_the_last_pressure_slot() -> None:
    resolve = handler_steel_round_resolve.HandlerSteelRoundResolve()
    default = resolve.handle(_request({"red-3": 2}))
    reverse = resolve.handle(_request({"red-3": 2}, reverse=True))
    assert default.state == reverse.state
    assert default.state.tanks["red-3"].pressure == 6
    for result, kind, source in (default, "capacitor", "red-3"), (reverse, "support", "red-4"):
        (event,) = result.events
        assert (event.kind, event.tank_id, event.target, event.amount, event.reason) == (
            kind,
            source,
            "red-3",
            1,
            "pressure",
        )


def test_recovery_uses_resolved_positions_in_roster_order_and_excludes_self() -> None:
    request = _request({"red-3": 0, "red-4": 1, "red-5": 0, "blue-3": 0})
    orders = dict(request.orders)
    # Move the red Support one step out of reach of red-5, staying near red-3.
    orders["red-4"] = rules.Order(path=((2, 13),), action="Hold")
    result = handler_steel_round_resolve.HandlerSteelRoundResolve().handle(
        request.evolve(update={"orders": orders})
    )
    assert [(e.kind, e.target, e.amount) for e in result.events if e.reason == "pressure"] == [
        ("capacitor", "red-3", 2),
        ("support", "red-3", 1),
        ("capacitor", "red-4", 2),
        ("capacitor", "red-5", 2),
        ("support", "blue-3", 1),
    ]
    assert [result.state.tanks[k].pressure for k in ("red-3", "red-4", "red-5", "blue-3")] == [
        6,
        5,
        5,
        4,
    ]


def test_terminal_round_receives_no_recovery() -> None:
    request = _request({"red-3": 0})
    last = request.state.evolve(update={"number": request.state.round_limit})
    result = handler_steel_round_resolve.HandlerSteelRoundResolve().handle(
        request.evolve(update={"state": last})
    )
    assert result == rules.resolve_round(last, request.orders)


def test_reject_drift_in_opening_board_orientation_and_fallen_loadout() -> None:
    request = _request({"red-3": 0})
    tanks = dict(request.state.tanks)
    tanks["blue-5"] = tanks["blue-5"].evolve(update={"hull": 0, "loadout": "sniper"})
    for change in ({"number": 1}, {"mirrored": True}, {"tanks": tanks}):
        state = request.state.evolve(update=change)
        with pytest.raises(ValueError, match="sealed manifest"):
            request.evolve(update={"state": state})


def test_untrusted_round_request_cannot_replace_resolved_grants() -> None:
    request = _request({"red-3": 0})
    raw = request.model_dump(mode="json")
    raw["manifest"]["capacitor"] = 0
    with pytest.raises(ValueError, match="ordered inputs"):
        model_steel_round_request.ModelSteelRoundRequest.model_validate(raw)


def test_recovery_rejects_an_opponent_or_an_invented_grant() -> None:
    award = {
        "kind": "support",
        "tank_id": "red-4",
        "target": "red-3",
        "amount": 1,
        "reason": "pressure",
    }
    for change in ({"target": "blue-3"}, {"amount": 0}, {"kind": "capacitor"}, {"step": 1}):
        with pytest.raises(ValueError):
            rules.Event.model_validate({**award, **change})
