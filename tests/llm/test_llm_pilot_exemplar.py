"""Tests for exemplar injection in the LLM pilot — exemplar doc §3 (injection).

Contract under test:
  - An ``LLMPilot`` constructed with exemplar packs CARRIES them: the system
    prompt it actually sends is the persona prompt + the formatted exemplar
    addendum (asserted via a capturing client — the literal exemplar content
    is present in the wire prompt).
  - Nothing about WHICH packs is hardcoded: a pilot without packs sends the
    unchanged persona prompt.
  - Through the effect boundary, LLM_COMPLETION_REQUESTED records
    ``exemplar_pack_ids`` and a ``system_prompt_sha256`` computed over the
    exact prompt string sent — the ledger-level carriage proof.
  - The request-payload member set is PINNED (0f2d575 discipline): growing it
    requires the TS mirror + regenerated fixtures in the same commit.
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4

import pytest

from steel_onslaught.contracts.boiler import ModelSOBoilerState
from steel_onslaught.contracts.exemplar import (
    ModelSOExemplarPack,
    ModelSOExemplarProvenance,
    ModelSOExemplarSliceRef,
    exemplar_content_hash,
)
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.llm.exemplars import format_exemplar_addendum
from steel_onslaught.llm.personas import get_persona
from steel_onslaught.llm.pilot import LLMPilot
from steel_onslaught.llm.schemas import LlmResponse, LlmUsage
from steel_onslaught.pilots.schemas import (
    ModelSOPilotObservation,
    ModelSOPilotWeaponView,
    ModelSOPosition,
)

_PACK_CONTENT = (
    "match match.test.0001:\n"
    "tick 4: fire_weapon(weapon_id=weapon.light.machine_gun) confidence=0.95 "
    ":: Target locked, pressure full - strike now.\n"
    "outcome: winner=player.a (last_mech_standing)"
)

_PACK = ModelSOExemplarPack(
    pack_id="pack.test.injection_v1",
    display_name="Injection Test Pack",
    provenance=ModelSOExemplarProvenance(
        pilot_kind="llm", model_id="glm-5.2", persona_id="berserker"
    ),
    slices=(ModelSOExemplarSliceRef(match_id="match.test.0001", event_ids=("01EVENTAAAA",)),),
    content=_PACK_CONTENT,
    content_hash=exemplar_content_hash(_PACK_CONTENT),
)


class _CapturingClient:
    """Records the exact prompts it is called with; answers a fixed decision."""

    def __init__(self) -> None:
        self.system_prompts: list[str] = []
        self.user_prompts: list[str] = []

    def complete(self, system_prompt: str, user_prompt: str, **opts: Any) -> LlmResponse:
        self.system_prompts.append(system_prompt)
        self.user_prompts.append(user_prompt)
        return LlmResponse(
            text='{"action": "remain", "confidence": 0.5, "rationale": "hold"}',
            usage=LlmUsage(prompt_tokens=10, completion_tokens=5),
            model="capture",
            finish_reason="stop",
        )


def _observation() -> ModelSOPilotObservation:
    return ModelSOPilotObservation(
        match_id="m",
        mech_id="mech.a",
        tick=1,
        match_elapsed_ticks=1,
        boiler=ModelSOBoilerState(
            match_id="m",
            mech_id="mech.a",
            tick=1,
            pressure_current=40,
            pressure_maximum=60,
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
                weapon_id="weapon.light.machine_gun",
                damage=8,
                range=12,
                pressure_cost=4,
                heat_generated=3,
                cooldown_remaining_ticks=0,
            )
        ],
        current_mode="assault",
        mode_lock_expired=True,
        position=ModelSOPosition(x=10, y=10),
        hp_percent=80.0,
        under_sensor_lock=False,
        has_line_of_sight_to_enemy=True,
        cover_cells_to_enemy=0,
        enemy_observations=[],
    )


# ---------------------------------------------------------------------------
# Carriage — the wire prompt actually contains the exemplar
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_exemplar_fed_pilot_sends_persona_prompt_plus_addendum() -> None:
    client = _CapturingClient()
    pilot = LLMPilot.from_persona_id(client=client, persona_id="berserker", exemplar_packs=(_PACK,))
    pilot.decide(_observation())
    assert len(client.system_prompts) == 1
    sent = client.system_prompts[0]
    persona = get_persona("berserker")
    assert sent == persona.system_prompt + format_exemplar_addendum((_PACK,))
    assert _PACK_CONTENT in sent  # the literal exemplar content is on the wire
    assert pilot.exemplar_pack_ids == ("pack.test.injection_v1",)


@pytest.mark.unit
def test_clean_pilot_sends_unchanged_persona_prompt() -> None:
    client = _CapturingClient()
    pilot = LLMPilot.from_persona_id(client=client, persona_id="berserker")
    pilot.decide(_observation())
    assert client.system_prompts == [get_persona("berserker").system_prompt]
    assert pilot.exemplar_pack_ids == ()


# ---------------------------------------------------------------------------
# Evidence — the effect records pack ids + the carriage hash
# ---------------------------------------------------------------------------


def _run_bound_pilot(
    exemplar_packs: tuple[ModelSOExemplarPack, ...],
) -> tuple[list[ModelSOEventEnvelope], _CapturingClient]:
    client = _CapturingClient()
    pilot = LLMPilot.from_persona_id(
        client=client, persona_id="berserker", exemplar_packs=exemplar_packs
    )
    captured: list[ModelSOEventEnvelope] = []
    pilot.bind_bus(emit=captured.append, match_id="match.test.effect", correlation_id=uuid4())
    pilot.decide(_observation())
    return captured, client


@pytest.mark.unit
def test_request_evidence_records_pack_ids_and_carriage_hash() -> None:
    captured, client = _run_bound_pilot((_PACK,))
    requests = [e for e in captured if e.event_type is SOEventType.LLM_COMPLETION_REQUESTED]
    assert len(requests) == 1
    payload = requests[0].payload
    assert payload["exemplar_pack_ids"] == ["pack.test.injection_v1"]
    # The carriage proof: the recorded sha256 is over the EXACT prompt string
    # the client received, which contains the exemplar content.
    sent = client.system_prompts[0]
    assert payload["system_prompt_sha256"] == hashlib.sha256(sent.encode("utf-8")).hexdigest()
    assert payload["system_prompt_len"] == len(sent)
    assert _PACK_CONTENT in sent


@pytest.mark.unit
def test_clean_request_evidence_records_empty_pack_ids() -> None:
    captured, client = _run_bound_pilot(())
    requests = [e for e in captured if e.event_type is SOEventType.LLM_COMPLETION_REQUESTED]
    assert len(requests) == 1
    payload = requests[0].payload
    assert payload["exemplar_pack_ids"] == []
    persona_prompt = get_persona("berserker").system_prompt
    assert (
        payload["system_prompt_sha256"]
        == hashlib.sha256(persona_prompt.encode("utf-8")).hexdigest()
    )
    assert client.system_prompts == [persona_prompt]


@pytest.mark.unit
def test_llm_request_payload_member_set_is_pinned() -> None:
    """Change-detector (0f2d575 discipline): the LLM_COMPLETION_REQUESTED
    payload surface is pinned. Growing it requires the TS mirror
    (frontend/src/types.ts) + regenerated Python-emitted fixtures in the SAME
    commit. If this fails, you changed the payload — update the pinned set
    here ONLY alongside those mirrors."""
    captured, _ = _run_bound_pilot((_PACK,))
    requests = [e for e in captured if e.event_type is SOEventType.LLM_COMPLETION_REQUESTED]
    assert set(requests[0].payload) == {
        "kind",
        "persona",
        "system_prompt_len",
        "user_prompt_len",
        "system_prompt_sha256",
        "exemplar_pack_ids",
    }
