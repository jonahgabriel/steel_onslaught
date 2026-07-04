"""Canonical event-payload samples for the TS type-parity contract — Task 31.

Emits one sample :class:`ModelSOEventEnvelope` per :class:`SOEventType` to
``frontend/src/__tests__/fixtures/<event_type>.json``.  The vitest suite
``frontend/src/__tests__/types_parity.test.ts`` parses each fixture through
the hand-written TS types in ``frontend/src/types.ts`` — any field added or
renamed in a Python event payload breaks that test until the TS type is
updated.

Regenerate whenever an event schema changes:

    uv run python -m tests.fixtures.event_samples

Payload shapes mirror the actual emitters:
  - MATCH_STARTED / VICTORY_DECLARED / MATCH_ENDED — lifecycle reducer models
  - MATCH_SCORED / HIT_RESOLVED — scoring reducer models
  - BOILER_* / HEAT_REDLINE_* — boiler + failure-cascade reducers
  - MODE_TRANSITION_* — mode reducer
  - SENSOR_OBSERVATION / PILOT_DECISION_MADE / *_INTENT — sensor + pilot tick
  - MOVEMENT_RESOLVED / MECH_SPAWNED — movement reducer payload contracts
  - WEAPON_FIRED / DAMAGE_APPLIED / MECH_DESTROYED / PILOT_KILLED — weapon,
    damage, and failure-cascade reducers
  - ARMOR_ABSORBED / PILOT_INJURED — declared in the design but not yet
    emitted by any reducer; samples carry the design-documented minimal shape
  - LLM_COMPLETION_REQUESTED / LLM_COMPLETION_RESOLVED — emitted by running the
    real ``LlmCompletionEffect`` over the deterministic ``StubLlmClient`` (the
    payloads are effect-emitted, not hand-authored)
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

from steel_onslaught.cards.actions import action_for_card
from steel_onslaught.cards.dealer import DealerCompute
from steel_onslaught.cards.registry import CardRegistry, DeckRegistry
from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.exemplar import (
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    applied_exemplar_record,
    exemplar_content_hash,
)
from steel_onslaught.contracts.pilot import ModelSOPilotSpec
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOPilotOverlay,
    ModelSOResolvedPilotRecord,
    compose,
    overlay_content_hash,
    spec_content_hash,
)
from steel_onslaught.events.card_payloads import (
    ModelSOCardsDiscardedPayload,
    ModelSOHandDealtPayload,
    ModelSOPlanCommittedPayload,
    ModelSOPlanRegister,
    ModelSORegisterResolvedPayload,
    SORegisterOutcome,
)
from steel_onslaught.events.envelope import (
    ModelSOEventEnvelope,
    ModelSOEventSubject,
    SOEventType,
    make_event,
)
from steel_onslaught.llm.effect import LlmCompletionEffect
from steel_onslaught.llm.stub import StubLlmClient
from steel_onslaught.match.rng import MatchRng
from steel_onslaught.match.state import ModelSOMechRuntimeState
from steel_onslaught.pilots.schemas import ModelSOPosition
from steel_onslaught.reducers.scoring import (
    ModelSOMatchScoredPayload,
    ModelSOPlayerScore,
    ModelSOScoredWinner,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = _REPO_ROOT / "frontend" / "src" / "__tests__" / "fixtures"

_MATCH_ID = "match.fixture.0001"
_EMITTED_AT = "2026-04-30T00:00:00+00:00"
_EMITTED_AT_DT = datetime(2026, 4, 30, tzinfo=UTC)
_PRODUCER = "node.fixture_emitter"
_SUBJECT_A = ModelSOEventSubject(mech_id="mech.a.01", player_id="player.a")
_SUBJECT_B = ModelSOEventSubject(mech_id="mech.b.01", player_id="player.b")

# Fixed prompts driving the LLM-evidence fixtures. The StubLlmClient response —
# and therefore the resolved payload's token counts / text_len — is a pure
# function of these, so the fixtures stay deterministic across runs.
_LLM_SYSTEM_PROMPT = "You are a berserker mech pilot. Decide the next action."
_LLM_USER_PROMPT = "Enemy sighted. Report your intent as JSON."
_LLM_PERSONA = "berserker"

# Deterministic ONEX workflow correlation id, shared across every fixture
# event (uuid5 from a fixed namespace + the fixture match id — stable across
# runs so the checked-in JSON fixtures don't churn).
_CORRELATION_ID: UUID = uuid5(UUID(int=0), _MATCH_ID)

# Fixed seed / seat for the card-event fixtures. The DealerCompute deal — and
# therefore the HAND_DEALT card ids — is a pure function of (seed, tick, seat,
# deck), so the fixtures stay deterministic across runs.
_CARD_MATCH_SEED = 20260703
_CARD_SEAT = "a"

# Deterministic exemplar pack for the provenance fixtures (exemplar
# cross-pollination Phase 0). Fixed content; the content_hash is computed by
# the REAL hash function (never hand-authored), so the fixture pins the exact
# applied-pack shape MATCH_STARTED and LLM_COMPLETION_REQUESTED record.
_EXEMPLAR_CONTENT = (
    "match match.fixture.9999:\n"
    "tick 3: fire_weapon(weapon_id=module.weapon.machine_gun) confidence=0.9 "
    ":: Close range, full pressure - commit to the alpha strike.\n"
    "outcome: winner=player.a (last_mech_standing)"
)
_EXEMPLAR_PACK = ModelSOExemplarPack(
    pack_id="pack.fixture.glm_berserker",
    display_name="GLM Berserker Trace (Fixture)",
    provenance=ModelSOExemplarProvenance(
        pilot_kind="llm", model_id="glm-5.2", persona_id="berserker"
    ),
    slices=(
        ModelSOExemplarSliceRef(
            match_id="match.fixture.9999",
            event_ids=("01FIXTUREEXEMPLARDECISION0", "01FIXTUREEXEMPLARVICTORY00"),
        ),
    ),
    content=_EXEMPLAR_CONTENT,
    content_hash=exemplar_content_hash(_EXEMPLAR_CONTENT),
)


def _card_event_payloads() -> dict[SOEventType, dict[str, Any]]:
    """The four card-system event payloads, in declaration order.

    HAND_DEALT is genuinely COMPUTED by running the real ``DealerCompute`` over
    the default deck contract (seeded, deterministic); the plan/register/discard
    payloads are built from the resulting hand so the fixtures cross-reference
    real card ids. All are dumped from their typed payload models (never
    hand-authored dicts).
    """
    decks = DeckRegistry.load()
    cards = CardRegistry.load()
    decks.validate_against_cards(cards)
    deck = decks.default()
    deal = DealerCompute().spawn_deal_for_seat(
        deck=deck, match_rng=MatchRng(match_seed=_CARD_MATCH_SEED), seat=_CARD_SEAT, tick=0
    )
    hand = deal.hand
    lead_card = cards.require(hand[0])

    hand_dealt = ModelSOHandDealtPayload(
        seat=_CARD_SEAT,
        deck_id=deck.id,
        card_ids=hand,
        hand_size=deck.hand_size,
        deck_remaining=len(deal.state.draw_pile),
        reshuffled=deal.reshuffled,
    )
    plan_committed = ModelSOPlanCommittedPayload(
        seat=_CARD_SEAT,
        registers=tuple(
            ModelSOPlanRegister(register_index=i, card_id=card_id) for i, card_id in enumerate(hand)
        ),
        rationale="Program the whole hand: pressure the opponent, vent last.",
        confidence=0.8,
    )
    register_resolved = ModelSORegisterResolvedPayload(
        seat=_CARD_SEAT,
        register_index=0,
        card_id=lead_card.id,
        action=action_for_card(lead_card).value,
        outcome=SORegisterOutcome.RESOLVED,
        priority=lead_card.priority,
        priority_rank=0,
        fill_reason=None,
    )
    cards_discarded = ModelSOCardsDiscardedPayload(
        seat=_CARD_SEAT,
        card_ids=(lead_card.id,),
        reason="played",
    )
    return {
        SOEventType.HAND_DEALT: hand_dealt.model_dump(mode="json"),
        SOEventType.PLAN_COMMITTED: plan_committed.model_dump(mode="json"),
        SOEventType.REGISTER_RESOLVED: register_resolved.model_dump(mode="json"),
        SOEventType.CARDS_DISCARDED: cards_discarded.model_dump(mode="json"),
    }


def _resolved_pilot_records() -> list[dict[str, Any]]:
    """MATCH_STARTED per-seat provenance, computed by the REAL composition
    machinery (``compose`` + content hashes), never hand-authored hashes.

    Built from an inline base spec + overlay (not the shipped contract files)
    so the fixture stays deterministic and does not churn when contract data
    is rebalanced. Seat A demonstrates an overlay-bound, EXEMPLAR-FED pilot
    (the applied pack built by the real ``applied_exemplar_record``); seat B a
    plain spec-resolved pilot (empty overlays, no exemplar packs).
    """
    base = ModelSOPilotSpec.model_validate(
        {
            "id": "pilot.llm.berserker",
            "display_name": "LLM Berserker (Fixture)",
            "archetype": "llm",
            "lineage": {"parent": "pilot.template.llm"},
            "parameters": {"persona": "berserker", "provider": "stub"},
        }
    )
    overlay = ModelSOPilotOverlay.model_validate(
        {"target": "pilot.llm.berserker", "parameters": {"provider": "glm-5.2"}}
    )
    composed = compose(base, overlay)
    record_a = ModelSOResolvedPilotRecord(
        mech_id="mech.a.01",
        pilot_spec_id=composed.id,
        pilot_spec_hash=spec_content_hash(composed),
        overlays=(
            ModelSOAppliedOverlay(overlay_id="glm", overlay_hash=overlay_content_hash(overlay)),
        ),
        exemplar_packs=(applied_exemplar_record(_EXEMPLAR_PACK),),
    )
    record_b = ModelSOResolvedPilotRecord(
        mech_id="mech.b.01",
        pilot_spec_id="pilot.template.aggressive",
        pilot_spec_hash=spec_content_hash(
            ModelSOPilotSpec.model_validate(
                {
                    "id": "pilot.template.aggressive",
                    "display_name": "Aggressive Template (Fixture)",
                    "archetype": "aggressive",
                    "lineage": {"parent": None},
                    "parameters": {
                        "vent_at_heat_margin": 8,
                        "idle_vent_heat_threshold": 60,
                        "mode_switch_pressure_floor": 30,
                        "mode_switch_heat_ceiling": 70,
                        "weapon_preference": "highest_damage",
                    },
                }
            )
        ),
        overlays=(),
    )
    return [record_a.model_dump(mode="json"), record_b.model_dump(mode="json")]


_ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32 (ULID)


def _event_id(event_type: SOEventType) -> str:
    """Deterministic 26-char ULID-shaped id, unique per event type."""
    stem = "".join(c for c in event_type.value.upper() if c in _ULID_ALPHABET)
    return (f"01{stem}" + "0" * 26)[:26]


def _message_id(event_type: SOEventType) -> UUID:
    """Deterministic ONEX message UUID, unique per event type (uuid5)."""
    return uuid5(_CORRELATION_ID, event_type.value)


def _mech_state(
    *,
    mech_id: str,
    player_id: str,
    x: int,
    y: int,
    facing: int,
) -> ModelSOMechRuntimeState:
    boiler = ModelSOBoilerState(
        match_id=_MATCH_ID,
        mech_id=mech_id,
        tick=0,
        pressure_current=45,
        pressure_maximum=90,
        regeneration_per_tick=5,
        heat_current=0,
        heat_redline_threshold=70,
        heat_rupture_threshold=100,
        heat_vent_rate=8,
        status_redline=False,
        status_rupture_warning=False,
        status_disabled=False,
        status_ruptured=False,
        modifier_heat_weapon_pressure=1.0,
        modifier_venting_penalty=0.0,
        modifier_mode_switch_heat_delta=0,
    )
    return ModelSOMechRuntimeState(
        mech_id=mech_id,
        player_id=player_id,
        loadout_id="loadout.fixture.alpha",
        pilot_id="pilot.aggressive",
        chassis_id="chassis.light_scout_mk1",
        chassis_class="light",
        sensor_ids=("module.sensor.short_range_scanner",),
        gizmo_ids=("module.gizmo.targeting_assist",),
        base_speed=3,
        position=ModelSOPosition(x=x, y=y),
        facing=facing,
        speed=3,
        hp=100,
        hp_max=100,
        armor_value=10,
        armor_max=10,
        current_mode="recon",
        weapon_cooldowns={"module.weapon.machine_gun": 0},
        boiler=boiler,
    )


def _sample_payloads() -> dict[SOEventType, dict[str, Any]]:
    """One canonical payload per event type, in declaration order."""
    mech_a = _mech_state(mech_id="mech.a.01", player_id="player.a", x=5, y=5, facing=90)
    mech_b = _mech_state(mech_id="mech.b.01", player_id="player.b", x=35, y=35, facing=270)
    scored = ModelSOMatchScoredPayload(
        match_id=_MATCH_ID,
        winner=ModelSOScoredWinner(player_id="player.a", mech_id="mech.a.01"),
        scores={
            "player.a": ModelSOPlayerScore(
                victory=1,
                damage_dealt=120,
                damage_efficiency=1.5,
                pressure_efficiency=0.8,
                overload_penalty=0,
                replay_validity=1,
                final_score=220,
            ),
            "player.b": ModelSOPlayerScore(
                victory=0,
                damage_dealt=60,
                damage_efficiency=0.75,
                pressure_efficiency=0.6,
                overload_penalty=10,
                replay_validity=1,
                final_score=95,
            ),
        },
        winner_player_id="player.a",
        winner_loadout_id="loadout.fixture.alpha",
        winner_score=220,
        loser_player_id="player.b",
        loser_score=95,
        duration_ticks=42,
        scored_at=_EMITTED_AT,
        is_draw=False,
    )
    return {
        SOEventType.MATCH_STARTED: {
            "seed": 12345,
            "max_ticks": 200,
            "mechs": [mech_a.model_dump(mode="json"), mech_b.model_dump(mode="json")],
            "arena": {
                "arena_id": "foundry",
                "size": 40,
                "spawn_a": {"x": 5, "y": 5},
                "spawn_b": {"x": 35, "y": 35},
                "obstacles": [{"x": 19, "y": 19}, {"x": 20, "y": 20}, {"x": 10, "y": 14}],
            },
            # W-C resolved-contract provenance + experiment identity. All three
            # are OPTIONAL on the wire (the runner omits them when absent —
            # pre-W-C ledgers keep parsing); the fixture carries them so the TS
            # parity test pins the present-case parse.
            "pilots": _resolved_pilot_records(),
            "experiment_id": "exp.fixture.ctx-arms-v1",
            "arm_id": "arm.exemplar_on",
        },
        SOEventType.MATCH_TICK: {},
        SOEventType.MECH_SPAWNED: {"position": {"x": 5, "y": 5}, "facing": 90},
        SOEventType.SENSOR_OBSERVATION: {
            "enemy_mech_id": "mech.b.01",
            "distance_estimate": 12.4,
            "confidence": 0.85,
            "cover_cells": 1,
            "heat_estimate": 55.0,
            "mode_estimate": "assault",
        },
        SOEventType.PILOT_DECISION_MADE: {
            "action": "fire_weapon",
            "action_params": {"weapon_id": "module.weapon.machine_gun"},
            "reason_code": "target_in_range",
            "confidence": 0.9,
            "considered_actions": [
                {"action": "fire_weapon", "score": 0.9},
                {"action": "move", "score": 0.4},
            ],
            # card_id mirrors the real ``_decision_payload`` emitter (pilot_tick):
            # always present, None for REMAIN and for non-card matches.
            "card_id": None,
        },
        SOEventType.MOVE_INTENT: {"direction": "toward_enemy", "speed": "full"},
        SOEventType.WEAPON_FIRE_INTENT: {"weapon_id": "module.weapon.machine_gun"},
        SOEventType.MODE_SWITCH_INTENT: {"target_mode": "assault"},
        SOEventType.VENT_INTENT: {},
        SOEventType.MOVEMENT_RESOLVED: {
            "from": {"x": 5, "y": 5},
            "to": {"x": 7, "y": 6},
            "ticks_consumed": 1,
            "pressure_consumed": 2,
        },
        SOEventType.BOILER_UPDATED: {
            "pressure_before": 45,
            "pressure_after": 50,
            "heat_before": 20,
            "heat_after": 12,
        },
        SOEventType.HEAT_REDLINE_ENTERED: {"heat": 72, "redline_threshold": 70},
        SOEventType.HEAT_REDLINE_EXITED: {"heat": 64, "redline_threshold": 70},
        SOEventType.BOILER_OVERLOADED: {
            "heat": 78,
            "redline_threshold": 70,
            "redline_consecutive_ticks": 3,
            "accuracy_penalty_next_fire": 0.25,
            "mode_switch_disabled_until": 14,
        },
        SOEventType.BOILER_RUPTURED: {
            "cause": "heat_threshold",
            "heat": 100,
            "rupture_threshold": 100,
            "direct_damage": 40,
            "area_damage": 15,
            "area_radius_cells": 3,
        },
        SOEventType.MODE_TRANSITION_STARTED: {
            "from_mode": "recon",
            "to_mode": "assault",
            "costs": {"pressure": 10, "heat": 5, "transition_ticks": 2},
            "sensor_dropout_ticks": 1,
            "evasion_penalty": 0.2,
        },
        SOEventType.MODE_TRANSITION_COMPLETED: {
            "from_mode": "recon",
            "new_mode": "assault",
            "mode_lock_until": 12,
        },
        SOEventType.WEAPON_FIRED: {
            "weapon_id": "module.weapon.machine_gun",
            "target_id": "mech.b.01",
            "hit_probability": 0.65,
            "pressure_cost": 4,
            "heat_generated": 6,
            "cover_penalty": 0.2,
            "movement_bonus": 0.15,
        },
        SOEventType.HIT_RESOLVED: {
            "attacker_id": "mech.a.01",
            "defender_id": "mech.b.01",
            "result": {"hit": True, "damage_after_armor": 8},
        },
        SOEventType.ARMOR_ABSORBED: {
            "target_id": "mech.b.01",
            "absorbed_amount": 4,
            "armor_after": 6,
        },
        SOEventType.DAMAGE_APPLIED: {
            "target_id": "mech.b.01",
            "damage": 8,
            "cause": "weapon_hit",
            "hp_after": 92,
            "source_mech_id": "mech.a.01",
            "radius_cells": 0,
        },
        SOEventType.PILOT_INJURED: {"mech_id": "mech.b.01"},
        SOEventType.PILOT_KILLED: {
            "mech_id": "mech.b.01",
            "survival_probability": 0.7,
            "roll": 0.95,
            "safety_gizmos_equipped": 1,
        },
        SOEventType.MECH_DESTROYED: {
            "cause": "boiler_rupture",
            "source_mech_id": "mech.a.01",
        },
        SOEventType.VICTORY_DECLARED: {
            "winner_player_id": "player.a",
            "reason": "last_mech_standing",
        },
        SOEventType.MATCH_ENDED: {"reason": "last_mech_standing", "winner_id": "player.a"},
        SOEventType.MATCH_SCORED: scored.model_dump(mode="json"),
        # Card-system events (Phase 1): HAND_DEALT is computed by the real
        # DealerCompute; the rest are dumped from their typed payload models.
        **_card_event_payloads(),
    }


def _llm_effect_envelopes() -> dict[SOEventType, ModelSOEventEnvelope]:
    """The two LLM-evidence fixtures, emitted by the ACTUAL effect node.

    Runs :class:`LlmCompletionEffect` over the deterministic
    :class:`StubLlmClient` and captures the events it publishes on the bus, so
    the payloads are Python-effect-emitted (never hand-authored). Only the
    non-deterministic identity fields (event_id / message_id / emitted_at) are
    re-stamped to the fixture-canonical deterministic values; the effect's
    payload, subject, and event_type are preserved verbatim.
    """
    captured: list[ModelSOEventEnvelope] = []
    LlmCompletionEffect(
        client=StubLlmClient(),
        match_id=_MATCH_ID,
        correlation_id=_CORRELATION_ID,
        emit=captured.append,
    ).complete(
        tick=7,
        mech_id="mech.a.01",
        system_prompt=_LLM_SYSTEM_PROMPT,
        user_prompt=_LLM_USER_PROMPT,
        persona=_LLM_PERSONA,
        # Pins the exemplar-fed request shape (pack ids ride the evidence; the
        # effect computes system_prompt_sha256 over the actual prompt string).
        exemplar_pack_ids=(_EXEMPLAR_PACK.pack_id,),
    )
    result: dict[SOEventType, ModelSOEventEnvelope] = {}
    for env in captured:
        result[env.event_type] = make_event(
            event_id=_event_id(env.event_type),
            message_id=_message_id(env.event_type),
            emitted_at=_EMITTED_AT_DT,
            match_id=env.match_id,
            correlation_id=_CORRELATION_ID,
            tick=env.tick,
            sequence_in_tick=env.sequence_in_tick,
            producer_node=env.producer_node,
            subject=env.subject,
            event_type=env.event_type,
            payload=env.payload,
        )
    return result


def build_sample_envelopes() -> dict[SOEventType, ModelSOEventEnvelope]:
    """One deterministic envelope per event type."""
    envelopes: dict[SOEventType, ModelSOEventEnvelope] = {}
    for event_type, payload in _sample_payloads().items():
        subject = _SUBJECT_B if event_type in _DEFENDER_SUBJECT_EVENTS else _SUBJECT_A
        envelopes[event_type] = make_event(
            event_id=_event_id(event_type),
            message_id=_message_id(event_type),
            emitted_at=_EMITTED_AT_DT,
            match_id=_MATCH_ID,
            correlation_id=_CORRELATION_ID,
            tick=0 if event_type is SOEventType.MATCH_STARTED else 7,
            sequence_in_tick=0,
            producer_node=_PRODUCER,
            subject=subject,
            event_type=event_type,
            payload=payload,
        )
    # The two LLM-evidence types are emitted by the real effect node (Python-
    # emitted payloads), not the hand-written _sample_payloads table above.
    envelopes.update(_llm_effect_envelopes())
    return envelopes


_DEFENDER_SUBJECT_EVENTS = frozenset(
    {
        SOEventType.DAMAGE_APPLIED,
        SOEventType.PILOT_INJURED,
        SOEventType.PILOT_KILLED,
        SOEventType.MECH_DESTROYED,
    }
)


def emit_fixtures(out_dir: Path | None = None) -> list[Path]:
    """Write one ``<event_type>.json`` per event type; return written paths."""
    target = FIXTURES_DIR if out_dir is None else out_dir
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for event_type, envelope in build_sample_envelopes().items():
        path = target / f"{event_type.value}.json"
        path.write_text(envelope.model_dump_json(indent=2) + "\n")
        written.append(path)
    return sorted(written)


if __name__ == "__main__":
    for fixture_path in emit_fixtures():
        print(fixture_path.relative_to(_REPO_ROOT))
