"""BrowserHumanPilot — the Phase-2 person-vs-AI seam fed by WS ingress.

The pilot blocks in ``program`` (match thread) until ``submit_command`` (server
thread) validates a browser plan-commit against the open plan phase. These tests
drive both sides directly (a worker thread runs ``program``; the test thread
plays the browser), proving: the command validation invariants at the ingress
boundary, the block/resume handoff, the honest timeout fill, and that ``decide``
(the per-tick seam) fails fast on this register-only pilot.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import pytest

from steel_onslaught.cards.program import ProgrammingPilot
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.events.card_payloads import ModelSOPlanCommittedPayload
from steel_onslaught.pilots.browser_human import PLAN_COMMAND_KIND, BrowserHumanPilot
from steel_onslaught.pilots.schemas import (
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
    ModelSOSensorReading,
)

_CARDS = CardRegistry.load()
_HAND = (
    "card.attack.fire_primary",
    "card.movement.advance",
    "card.vent.emergency_vent",
    "card.attack.fire_secondary",
    "card.special.mode_recon",
)


def _obs(hand: tuple[str, ...] = _HAND) -> ModelSOPilotObservation:
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a.01",
        tick=0,
        match_elapsed_ticks=0,
        boiler=ModelSOBoilerState(
            match_id="m",
            mech_id="mech.a.01",
            tick=0,
            pressure_current=60,
            pressure_maximum=90,
            regeneration_per_tick=5,
            heat_current=10,
            heat_redline_threshold=80,
            heat_rupture_threshold=100,
            heat_vent_rate=5,
            status_redline=False,
            status_rupture_warning=False,
            status_disabled=False,
            status_ruptured=False,
            modifier_heat_weapon_pressure=1.0,
            modifier_venting_penalty=0.0,
            modifier_mode_switch_heat_delta=0,
        ),
        weapons=[
            ModelSOPilotWeaponView(
                weapon_id="w0",
                damage=20,
                range=20,
                pressure_cost=8,
                heat_generated=10,
                cooldown_remaining_ticks=0,
            )
        ],
        current_mode="assault",
        mode_lock_expired=True,
        position=ModelSOPosition(x=0, y=0),
        hp_percent=100.0,
        under_sensor_lock=False,
        hand=tuple(_CARDS.require(cid) for cid in hand),
        enemy_observations=[
            ModelSOSensorReading(
                enemy_mech_id="mech.b.01", tick=0, distance_estimate=5.0, confidence=0.95
            )
        ],
    )


def _wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached within timeout")


class _OpenPlanPhase:
    """Run ``program`` on a worker thread with an open expectation.

    Entering blocks until the plan phase is open (``submit_command`` can be
    validated); exiting joins the worker (a valid submit, else the pilot's
    timeout fill, releases it).
    """

    def __init__(
        self, pilot: BrowserHumanPilot, obs: ModelSOPilotObservation, free_indices: tuple[int, ...]
    ) -> None:
        self._pilot = pilot
        self._obs = obs
        self._free = free_indices
        self.payload: ModelSOPlanCommittedPayload | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        self.payload = self._pilot.program(self._obs, seat="a", free_indices=self._free)

    def __enter__(self) -> _OpenPlanPhase:
        self._thread.start()
        _wait_until(lambda: self._pilot._expectation is not None)
        return self

    def __exit__(self, *exc: object) -> None:
        self._thread.join(timeout=3.0)


def _command(
    *card_ids: str, kind: str | None = PLAN_COMMAND_KIND, seat: str = "a"
) -> dict[str, object]:
    registers = [{"register_index": i, "card_id": cid} for i, cid in enumerate(card_ids)]
    command: dict[str, object] = {"seat": seat, "registers": registers}
    if kind is not None:
        command["kind"] = kind
    return command


# ---------------------------------------------------------------------------
# Protocol + register-only surface
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_browser_human_is_a_programming_pilot() -> None:
    assert isinstance(BrowserHumanPilot(), ProgrammingPilot)


@pytest.mark.unit
def test_decide_is_register_only_and_fails_fast() -> None:
    with pytest.raises(RuntimeError, match="register-mode only"):
        BrowserHumanPilot().decide(_obs())


@pytest.mark.integration
def test_command_before_plan_phase_is_buffered_then_resolved() -> None:
    # The runner deals every seat's hand (the browser's cue to commit) BEFORE it
    # calls program on this seat, so a command can race in ahead of the open
    # plan phase. It must be buffered (accepted, returns None) and resolved the
    # moment the phase opens — not dropped.
    pilot = BrowserHumanPilot(timeout_seconds=3.0)
    assert pilot.submit_command(_command(*_HAND)) is None  # buffered pre-open
    payload = pilot.program(_obs(), seat="a", free_indices=(0, 1, 2, 3, 4))
    assert [r.card_id for r in payload.registers] == list(_HAND)
    assert payload.confidence == 1.0


# ---------------------------------------------------------------------------
# The block/resume handoff
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_valid_command_unblocks_program_with_the_committed_plan() -> None:
    pilot = BrowserHumanPilot(timeout_seconds=3.0)
    with _OpenPlanPhase(pilot, _obs(), (0, 1, 2, 3, 4)) as phase:
        assert pilot.submit_command(_command(*_HAND)) is None
    assert phase.payload is not None
    assert [r.card_id for r in phase.payload.registers] == list(_HAND)
    assert phase.payload.confidence == 1.0
    assert phase.payload.seat == "a"
    assert "browser" in (phase.payload.rationale or "")


@pytest.mark.integration
def test_partial_free_indices_commit(tmp_path: object) -> None:
    # Heat-lock: only the last two registers are free — the command must cover
    # exactly {3, 4}, mapped in free-index order.
    pilot = BrowserHumanPilot(timeout_seconds=3.0)
    with _OpenPlanPhase(pilot, _obs(), (3, 4)) as phase:
        command = {
            "kind": PLAN_COMMAND_KIND,
            "seat": "a",
            "registers": [
                {"register_index": 3, "card_id": "card.movement.advance"},
                {"register_index": 4, "card_id": "card.attack.fire_primary"},
            ],
        }
        assert pilot.submit_command(command) is None
    assert phase.payload is not None
    assert [(r.register_index, r.card_id) for r in phase.payload.registers] == [
        (3, "card.movement.advance"),
        (4, "card.attack.fire_primary"),
    ]


# ---------------------------------------------------------------------------
# Ingress validation — every rejection is a machine-readable code, never a raise
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("not-a-dict", "malformed_command"),
        ({"seat": "a", "registers": "nope"}, "malformed_command"),
        ({"kind": "wrong.kind", "seat": "a", "registers": []}, "wrong_kind"),
        ({"seat": "b", "registers": []}, "wrong_seat"),
        # Too few registers (must cover all 5 free indices).
        (
            {
                "seat": "a",
                "registers": [{"register_index": 0, "card_id": "card.attack.fire_primary"}],
            },
            "registers_must_cover_free_indices",
        ),
        # A card not in hand.
        (
            {
                "seat": "a",
                "registers": [
                    {"register_index": 0, "card_id": "card.special.mode_evasion"},
                    {"register_index": 1, "card_id": "card.movement.advance"},
                    {"register_index": 2, "card_id": "card.vent.emergency_vent"},
                    {"register_index": 3, "card_id": "card.attack.fire_secondary"},
                    {"register_index": 4, "card_id": "card.special.mode_recon"},
                ],
            },
            "card_not_in_hand",
        ),
        # Duplicate register index.
        (
            {
                "seat": "a",
                "registers": [
                    {"register_index": 0, "card_id": "card.attack.fire_primary"},
                    {"register_index": 0, "card_id": "card.movement.advance"},
                    {"register_index": 2, "card_id": "card.vent.emergency_vent"},
                    {"register_index": 3, "card_id": "card.attack.fire_secondary"},
                    {"register_index": 4, "card_id": "card.special.mode_recon"},
                ],
            },
            "duplicate_register",
        ),
    ],
)
def test_ingress_rejections(command: object, expected: str) -> None:
    pilot = BrowserHumanPilot(timeout_seconds=1.5)
    with _OpenPlanPhase(pilot, _obs(), (0, 1, 2, 3, 4)):
        assert pilot.submit_command(command) == expected
        # A rejected command must NOT resolve the plan phase — a following valid
        # command still succeeds.
        assert pilot.submit_command(_command(*_HAND)) is None


@pytest.mark.integration
def test_a_card_may_fill_two_registers_only_up_to_hand_multiplicity() -> None:
    # The hand holds exactly one fire_primary → programming it twice must fail.
    pilot = BrowserHumanPilot(timeout_seconds=1.5)
    with _OpenPlanPhase(pilot, _obs(), (0, 1)):
        dup = {
            "seat": "a",
            "registers": [
                {"register_index": 0, "card_id": "card.attack.fire_primary"},
                {"register_index": 1, "card_id": "card.attack.fire_primary"},
            ],
        }
        assert pilot.submit_command(dup) == "card_not_in_hand"
        # A legal two-card plan releases the phase.
        legal = {
            "seat": "a",
            "registers": [
                {"register_index": 0, "card_id": "card.attack.fire_primary"},
                {"register_index": 1, "card_id": "card.movement.advance"},
            ],
        }
        assert pilot.submit_command(legal) is None


# ---------------------------------------------------------------------------
# Timeout fallback — a bounded wait fills deterministically (honest, conf 0)
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_timeout_falls_back_to_highest_priority_fill() -> None:
    pilot = BrowserHumanPilot(timeout_seconds=0.1)
    # No command ever arrives; program() must return a deterministic fill, not hang.
    payload = pilot.program(_obs(), seat="a", free_indices=(0, 1, 2, 3, 4))
    assert len(payload.registers) == 5
    assert payload.confidence == 0.0
    assert "timed out" in (payload.rationale or "")
    # Every free register still carries a real hand card.
    assert {r.card_id for r in payload.registers} <= set(_HAND)
