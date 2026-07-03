"""Fold behavior for the four card events — card system Phase 1.

Three of the four card ``SOEventType`` members stay fold no-ops (they never
perturb canonical combat state or replay-validity): ``PLAN_COMMITTED`` and
``REGISTER_RESOLVED`` are Phase-2 shapes, and ``CARDS_DISCARDED`` is river
telemetry (the following HAND_DEALT snapshot already reflects the removal).

``HAND_DEALT`` is the one that folds: it is a full-hand snapshot that updates
``ModelSOMatchState.hands`` (keyed by mech_id) while leaving mech/combat state
byte-identical. Because ``hands`` defaults empty, a match that emits no
HAND_DEALT keeps state equality and replay-validity exactly as before.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from omnibase_core.models.common.model_envelope import ModelEnvelope

from steel_onslaught.events.envelope import ModelSOEventEnvelope, ModelSOEventSubject, SOEventType
from steel_onslaught.match.fold import MatchContractCatalog, MatchStateFold

_MATCH_ID = "match.test.card-noop"

# The card events that must remain pure fold no-ops (HAND_DEALT is excluded —
# it now folds into state.hands, tested separately below).
_NOOP_CARD_EVENTS = (
    SOEventType.PLAN_COMMITTED,
    SOEventType.REGISTER_RESOLVED,
    SOEventType.CARDS_DISCARDED,
)


def _mech_payload(mech_id: str, player_id: str) -> dict[str, Any]:
    return {
        "mech_id": mech_id,
        "player_id": player_id,
        "loadout_id": "loadout.a",
        "pilot_id": "pilot.aggressive",
        "chassis_id": "chassis.medium.hunter_mk1",
        "chassis_class": "medium",
        "sensor_ids": [],
        "gizmo_ids": [],
        "base_speed": 4,
        "position": {"x": 5, "y": 5},
        "facing": 45,
        "speed": 4,
        "hp": 100,
        "hp_max": 100,
        "armor_value": 10,
        "armor_max": 10,
        "current_mode": "recon",
        "weapon_cooldowns": {},
        "boiler": {
            "match_id": _MATCH_ID,
            "mech_id": mech_id,
            "tick": 0,
            "pressure_current": 30,
            "pressure_maximum": 60,
            "regeneration_per_tick": 5,
            "heat_current": 0,
            "heat_redline_threshold": 80,
            "heat_rupture_threshold": 100,
            "heat_vent_rate": 5,
            "status_redline": False,
            "status_rupture_warning": False,
            "status_disabled": False,
            "status_ruptured": False,
            "modifier_heat_weapon_pressure": 1.0,
            "modifier_venting_penalty": 0.0,
            "modifier_mode_switch_heat_delta": 0,
        },
    }


def _env(event_type: SOEventType, *, tick: int, payload: dict[str, Any]) -> ModelSOEventEnvelope:
    return ModelSOEventEnvelope(
        event_id="01JCARDNOOPCARDNOOPCARDN00",
        match_id=_MATCH_ID,
        tick=tick,
        sequence_in_tick=0,
        producer_node="node.test",
        subject=ModelSOEventSubject(mech_id="mech.a.01", player_id="player.a"),
        event_type=event_type,
        payload=payload,
        envelope=ModelEnvelope(
            correlation_id=uuid4(), entity_id=_MATCH_ID, emitted_at=datetime.now(UTC)
        ),
    )


def _match_started() -> ModelSOEventEnvelope:
    return _env(
        SOEventType.MATCH_STARTED,
        tick=0,
        payload={
            "seed": 1,
            "max_ticks": 10,
            "mechs": [
                _mech_payload("mech.a.01", "player.a"),
                _mech_payload("mech.b.01", "player.b"),
            ],
        },
    )


def _fold() -> MatchStateFold:
    return MatchStateFold(_MATCH_ID, bus=None, catalog=MatchContractCatalog.load())


@pytest.mark.unit
@pytest.mark.parametrize("event_type", _NOOP_CARD_EVENTS)
def test_noop_card_event_is_a_fold_noop(event_type: SOEventType) -> None:
    baseline = _fold()
    baseline.apply(_match_started())
    state_before = baseline.state

    # A minimal but schema-valid-shaped payload; the fold never reads it.
    produced = baseline.delta(_env(event_type, tick=0, payload={"seat": "a"}))

    assert produced == []  # these card events emit nothing from the fold
    assert baseline.state == state_before  # state byte-identical


@pytest.mark.unit
def test_folding_noop_card_events_matches_not_folding_them() -> None:
    with_cards = _fold()
    without_cards = _fold()
    with_cards.apply(_match_started())
    without_cards.apply(_match_started())
    for event_type in _NOOP_CARD_EVENTS:
        with_cards.apply(_env(event_type, tick=0, payload={"seat": "a"}))
    assert with_cards.state == without_cards.state


@pytest.mark.unit
def test_hand_dealt_folds_into_hands_only() -> None:
    """HAND_DEALT updates state.hands (by mech_id) and nothing else."""
    fold = _fold()
    fold.apply(_match_started())
    state_before = fold.state
    assert state_before.hands == {}

    produced = fold.delta(
        _env(
            SOEventType.HAND_DEALT,
            tick=0,
            payload={
                "seat": "a",
                "deck_id": "deck.standard.v1",
                "card_ids": ["card.attack.fire_primary", "card.vent.emergency_vent"],
                "hand_size": 5,
                "deck_remaining": 20,
                "reshuffled": False,
            },
        )
    )

    assert produced == []  # HAND_DEALT emits nothing from the fold
    after = fold.state
    # Hands updated for the subject mech.
    assert after.hands == {"mech.a.01": ("card.attack.fire_primary", "card.vent.emergency_vent")}
    # Combat/mech state byte-identical (hands is the only delta).
    assert after.mech_states == state_before.mech_states
    assert after.model_copy(update={"hands": {}}) == state_before


@pytest.mark.unit
def test_hand_dealt_snapshot_replaces_not_appends() -> None:
    """A later HAND_DEALT for a mech replaces its hand (full-snapshot semantics)."""
    fold = _fold()
    fold.apply(_match_started())
    for card_ids in (
        ["card.attack.fire_primary", "card.movement.advance"],
        ["card.vent.emergency_vent"],  # replacement snapshot
    ):
        fold.apply(
            _env(
                SOEventType.HAND_DEALT,
                tick=0,
                payload={
                    "seat": "a",
                    "deck_id": "deck.standard.v1",
                    "card_ids": card_ids,
                    "hand_size": 5,
                    "deck_remaining": 20,
                    "reshuffled": False,
                },
            )
        )
    assert fold.state.hands == {"mech.a.01": ("card.vent.emergency_vent",)}
