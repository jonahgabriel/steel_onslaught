"""Tests for the LLM pilot (stub-driven, no network)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.llm.personas import BERSERKER, OPPORTUNIST, SNIPER, Persona
from steel_onslaught.llm.pilot import LLMPilot
from steel_onslaught.llm.schemas import LlmResponse, LlmUsage
from steel_onslaught.llm.stub import StubLlmClient
from steel_onslaught.pilots.schemas import (
    ModelSOPilotDecision,
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
    ModelSOSensorReading,
    SOPilotAction,
    SOPilotReasonCode,
)

# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


def _boiler(*, pressure: int = 40, heat: int = 10) -> ModelSOBoilerState:
    return ModelSOBoilerState(
        match_id="m",
        mech_id="mech.a",
        tick=1,
        pressure_current=pressure,
        pressure_maximum=60,
        regeneration_per_tick=5,
        heat_current=heat,
        heat_redline_threshold=80,
        heat_rupture_threshold=100,
        heat_vent_rate=5,
        status_redline=heat >= 80,
        status_rupture_warning=heat >= 90,
        status_disabled=False,
        status_ruptured=False,
        modifier_heat_weapon_pressure=1.0,
        modifier_venting_penalty=0.0,
        modifier_mode_switch_heat_delta=0,
    )


def _weapon(
    *, weapon_id: str = "weapon.light.machine_gun", cooldown: int = 0, weapon_range: int = 12
) -> ModelSOPilotWeaponView:
    return ModelSOPilotWeaponView(
        weapon_id=weapon_id,
        damage=8,
        range=weapon_range,
        pressure_cost=4,
        heat_generated=3,
        cooldown_remaining_ticks=cooldown,
    )


def _observation(
    *,
    weapons: list[ModelSOPilotWeaponView] | None = None,
    enemy_confidence: float | None = 0.9,
    enemy_distance: float = 8.0,
    enemy_heat: float | None = None,
    heat: int = 10,
    pressure: int = 40,
    hp_percent: float = 80.0,
    has_los: bool = True,
) -> ModelSOPilotObservation:
    """Build a one-mech observation with the fields the stub personas read.

    ``has_los`` defaults True so a firing persona has a clean lane; distance,
    confidence, enemy heat, own heat/pressure/hp are all knobs the table tests
    dial to straddle each persona's decision boundaries.
    """
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a",
        tick=1,
        match_elapsed_ticks=1,
        boiler=_boiler(heat=heat, pressure=pressure),
        weapons=weapons if weapons is not None else [_weapon()],
        current_mode="assault",
        mode_lock_expired=True,
        position=ModelSOPosition(x=10, y=10),
        hp_percent=hp_percent,
        under_sensor_lock=False,
        has_line_of_sight_to_enemy=has_los,
        enemy_observations=[
            ModelSOSensorReading(
                enemy_mech_id="mech.b",
                tick=1,
                distance_estimate=enemy_distance,
                confidence=enemy_confidence,
                heat_estimate=enemy_heat,
            )
        ]
        if enemy_confidence is not None
        else [],
    )


# ---------------------------------------------------------------------------
# Stub-driven decisions — doctrine tables (observation X ⇒ decision Y).
#
# Each persona embodies its doctrine as a rule over the *parsed* observation, so
# the tables straddle every branch: detection, range, line-of-sight, heat, and
# (for the opportunist) the enemy's estimated heat / own hp.
# ---------------------------------------------------------------------------


def _decide(persona: Persona, **obs_kwargs: Any) -> ModelSOPilotDecision:
    """Run one persona's stub over a constructed observation → decision."""
    return LLMPilot(client=StubLlmClient(), persona=persona).decide(_observation(**obs_kwargs))


# --- berserker: close, then fire the instant a weapon bites --------------------


@pytest.mark.unit
def test_berserker_charges_when_enemy_undetected() -> None:
    d = _decide(BERSERKER, enemy_confidence=None)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


@pytest.mark.unit
def test_berserker_fires_at_point_blank_with_los() -> None:
    """Point-blank + clean lane ⇒ fire."""
    d = _decide(BERSERKER, enemy_distance=2.0, has_los=True)
    assert d.action is SOPilotAction.FIRE_WEAPON
    assert d.reason_code is SOPilotReasonCode.LLM_DECISION
    assert d.rationale is not None


@pytest.mark.unit
def test_berserker_sprays_blind_when_los_blocked_in_range() -> None:
    """In range but cover in the lane ⇒ the reckless berserker fires anyway."""
    d = _decide(BERSERKER, enemy_distance=8.0, has_los=False)
    assert d.action is SOPilotAction.FIRE_WEAPON


@pytest.mark.unit
def test_berserker_closes_when_in_range_with_los_but_not_point_blank() -> None:
    """A clean lane at mid-range ⇒ keep bulling in to point-blank, don't sit."""
    d = _decide(BERSERKER, enemy_distance=8.0, has_los=True)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


@pytest.mark.unit
def test_berserker_closes_when_out_of_range() -> None:
    d = _decide(BERSERKER, enemy_distance=20.0, has_los=True)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


# --- sniper: hold the band, vent early, shoot the clean lock -------------------


@pytest.mark.unit
def test_sniper_fires_on_clean_high_confidence_lock_in_band() -> None:
    d = _decide(SNIPER, enemy_distance=10.0, enemy_confidence=0.9, has_los=True)
    assert d.action is SOPilotAction.FIRE_WEAPON


@pytest.mark.unit
def test_sniper_kites_when_enemy_crowds_inside_band() -> None:
    """Inside the inner band edge (0.6 x range = 7.2) ⇒ open the range."""
    d = _decide(SNIPER, enemy_distance=5.0, enemy_confidence=0.9, has_los=True)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "defensive"


@pytest.mark.unit
def test_sniper_advances_to_band_when_enemy_beyond_range() -> None:
    d = _decide(SNIPER, enemy_distance=20.0, enemy_confidence=0.9, has_los=True)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


@pytest.mark.unit
def test_sniper_kites_when_lane_is_fouled() -> None:
    """In-band but no line of sight ⇒ break contact rather than trade blind."""
    d = _decide(SNIPER, enemy_distance=10.0, enemy_confidence=0.9, has_los=False)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "defensive"


@pytest.mark.unit
def test_sniper_vents_proactively_on_high_heat() -> None:
    """Heat past 0.6 x rupture (>=60/100) ⇒ vent before the shot."""
    d = _decide(SNIPER, enemy_distance=10.0, enemy_confidence=0.9, has_los=True, heat=70)
    assert d.action is SOPilotAction.VENT


@pytest.mark.unit
def test_sniper_holds_when_undetected_advances_off_corner() -> None:
    d = _decide(SNIPER, enemy_confidence=None)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


# --- opportunist: wait, punish overheat, flank for the angle, cut losses -------


@pytest.mark.unit
def test_opportunist_waits_when_undetected() -> None:
    d = _decide(OPPORTUNIST, enemy_confidence=None)
    assert d.action is SOPilotAction.REMAIN


@pytest.mark.unit
def test_opportunist_punishes_overheating_enemy_with_a_clean_shot() -> None:
    d = _decide(
        OPPORTUNIST, enemy_distance=8.0, enemy_confidence=0.9, enemy_heat=70.0, has_los=True
    )
    assert d.action is SOPilotAction.FIRE_WEAPON


@pytest.mark.unit
def test_opportunist_presses_in_on_overheat_without_a_lane() -> None:
    d = _decide(
        OPPORTUNIST, enemy_distance=8.0, enemy_confidence=0.9, enemy_heat=70.0, has_los=False
    )
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


@pytest.mark.unit
def test_opportunist_disengages_when_losing_the_trade() -> None:
    d = _decide(
        OPPORTUNIST, enemy_distance=8.0, enemy_confidence=0.9, hp_percent=25.0, has_los=True
    )
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "defensive"


@pytest.mark.unit
def test_opportunist_flanks_toward_line_of_sight() -> None:
    d = _decide(OPPORTUNIST, enemy_distance=8.0, enemy_confidence=0.9, has_los=False)
    assert d.action is SOPilotAction.MOVE
    assert d.action_params.get("direction") == "toward_enemy"


@pytest.mark.unit
def test_opportunist_takes_a_clean_opening() -> None:
    d = _decide(OPPORTUNIST, enemy_distance=8.0, enemy_confidence=0.9, has_los=True)
    assert d.action is SOPilotAction.FIRE_WEAPON


@pytest.mark.unit
def test_rationale_carried_in_decision() -> None:
    """The LLM's rationale text flows into the decision (→ ledger evidence)."""
    d = _decide(BERSERKER, enemy_distance=2.0, has_los=True)
    assert d.rationale is not None
    assert len(d.rationale) > 0


# ---------------------------------------------------------------------------
# Fallback on failures (the robustness contract)
# ---------------------------------------------------------------------------


class _GarbageClient:
    """Returns unparseable text to exercise the fallback path."""

    def complete(self, system_prompt: str, user_prompt: str, **opts: Any) -> LlmResponse:
        return LlmResponse(text="this is not json {", usage=LlmUsage(), model="garbage")


class _CrashingClient:
    """Raises on every call to exercise the transport-failure fallback."""

    def complete(self, system_prompt: str, user_prompt: str, **opts: Any) -> LlmResponse:
        raise ConnectionError("network down")


@pytest.mark.unit
def test_fallback_on_malformed_json() -> None:
    """Malformed LLM output degrades to REMAIN, not a crash."""
    pilot = LLMPilot(client=_GarbageClient(), persona=BERSERKER)
    decision = pilot.decide(_observation())
    assert decision.action is SOPilotAction.REMAIN
    assert decision.reason_code is SOPilotReasonCode.LLM_FALLBACK
    assert "malformed JSON" in (decision.rationale or "")


@pytest.mark.unit
def test_fallback_on_transport_error() -> None:
    """A network/transport failure degrades to REMAIN, not a crash."""
    pilot = LLMPilot(client=_CrashingClient(), persona=BERSERKER)
    decision = pilot.decide(_observation())
    assert decision.action is SOPilotAction.REMAIN
    assert decision.reason_code is SOPilotReasonCode.LLM_FALLBACK


@pytest.mark.unit
def test_fallback_on_unavailable_action() -> None:
    """An LLM returning a valid action that's unavailable this tick falls back."""

    class _FireOnCooldown:
        def complete(self, system_prompt: str, user_prompt: str, **opts: Any) -> LlmResponse:
            return LlmResponse(
                text=json.dumps({"action": "fire_weapon", "action_params": {}, "confidence": 0.9}),
                usage=LlmUsage(),
                model="test",
            )

    pilot = LLMPilot(client=_FireOnCooldown(), persona=BERSERKER)
    # Weapon on cooldown → FIRE_WEAPON not available
    obs = _observation(weapons=[_weapon(cooldown=2)])
    decision = pilot.decide(obs)
    assert decision.action is SOPilotAction.REMAIN
    assert decision.reason_code is SOPilotReasonCode.LLM_FALLBACK
    assert "not available" in (decision.rationale or "")


# ---------------------------------------------------------------------------
# Satisfies the protocol
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_llm_pilot_satisfies_pilot_protocol() -> None:
    """LLMPilot is structurally compatible with PilotProtocol."""
    from steel_onslaught.pilots.schemas import PilotProtocol

    pilot = LLMPilot(client=StubLlmClient(), persona=BERSERKER)
    assert isinstance(pilot, PilotProtocol)
