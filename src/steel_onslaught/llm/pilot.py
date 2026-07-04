"""The LLM pilot — a pilot archetype that consults an LLM for each decision.

Implements ``PilotProtocol.decide(observation) -> ModelSOPilotDecision`` by:
  1. Serializing the observation to a compact prompt.
  2. Calling the LLM (via the replaceable ``ProtocolLlmClient`` seam).
  3. Parsing + validating the LLM's JSON response against the action vocabulary.
  4. Returning a decision (with the LLM's ``rationale``), OR degrading to REMAIN
     on any failure (timeout, malformed JSON, invalid action) — never crashing
     the match.

Nondeterministic by design (the LLM samples), but replay-validity holds: the
fold ignores ``PILOT_DECISION_MADE`` events (they're telemetry), and the
recorded ledger's resolved events replay identically regardless of how the
decision was produced.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from steel_onslaught.cards.play import (
    card_is_playable,
    constrain_decision_to_hand,
    resolve_card_to_action,
)
from steel_onslaught.llm.exemplars import format_exemplar_addendum
from steel_onslaught.llm.personas import Persona, get_persona
from steel_onslaught.llm.schemas import LlmResponse, ProtocolLlmClient

if TYPE_CHECKING:
    from steel_onslaught.contracts.exemplar import ModelSOExemplarPack
    from steel_onslaught.llm.effect import LlmCompletionEffect
from steel_onslaught.pilots.schemas import (
    ModelSOConsideredAction,
    ModelSOPilotDecision,
    ModelSOPilotObservation,
    SOPilotAction,
    SOPilotReasonCode,
    available_actions,
)

_LOG = logging.getLogger(__name__)

# Actions the LLM is allowed to return (a subset — emergency/module/disengage
# are not exposed to keep the prompt simple).
_LLM_ACTION_VOCAB: dict[str, SOPilotAction] = {
    "remain": SOPilotAction.REMAIN,
    "move": SOPilotAction.MOVE,
    "fire_weapon": SOPilotAction.FIRE_WEAPON,
    "switch_mode": SOPilotAction.SWITCH_MODE,
    "vent": SOPilotAction.VENT,
}

# The move-resolver's only recognized directions (match/runner.py::_resolve_move).
# An LLM MOVE naming anything else (e.g. an improvised compass 'e') is invalid
# output, not a legal intent — it must fall back, never emit an illegal
# MOVE_INTENT that hard-crashes the resolver.
_LEGAL_MOVE_DIRECTIONS: frozenset[str] = frozenset({"toward_enemy", "defensive"})


def _serialize_observation(obs: ModelSOPilotObservation) -> str:
    """Compact one-mech observation → prompt text (own state + noisy enemy)."""
    b = obs.boiler
    lines = [
        f"--- YOUR MECH (tick {obs.tick}) ---",
        f"hp: {obs.hp_percent:.0f}%  mode: {obs.current_mode}"
        f"  mode_lock_expired: {obs.mode_lock_expired}",
        f"position: ({obs.position.x},{obs.position.y})"
        f"  under_sensor_lock: {obs.under_sensor_lock}",
        f"terrain: line_of_sight_to_enemy: {obs.has_line_of_sight_to_enemy}"
        f"  cover_cells_to_enemy: {obs.cover_cells_to_enemy}"
        f"  cover_directions: [{', '.join(d.value for d in obs.cover_directions)}]"
        f"  blocked_directions: [{', '.join(d.value for d in obs.blocked_directions)}]"
        + (
            f"  estimated_hit_probability: {obs.estimated_hit_probability:.2f}"
            if obs.estimated_hit_probability is not None
            else ""
        )
        + "  (cover degrades enemy shots/locks at you AND yours at them;"
        " entering a cover cell costs +1 clamber; blocked = arena edge)",
        f"boiler: pressure {b.pressure_current}/{b.pressure_maximum}"
        f"  heat {b.heat_current}/{b.heat_rupture_threshold}"
        f"  redline: {b.status_redline}",
        "weapons:",
    ]
    for w in obs.weapons:
        lines.append(
            f"  - {w.weapon_id}: damage={w.damage} range={w.range} "
            f"pressure_cost={w.pressure_cost} heat_generated={w.heat_generated} "
            f"cooldown_remaining_ticks: {w.cooldown_remaining_ticks}"
        )
    if obs.enemy_observations:
        lines.append("--- ENEMY (noisy sensor readings, newest last) ---")
        for r in obs.enemy_observations[-3:]:  # last 3 readings
            lines.append(
                f"  tick {r.tick}: distance_estimate={r.distance_estimate:.1f} "
                f"confidence={r.confidence:.2f}"
                + (f" heat_estimate={r.heat_estimate}" if r.heat_estimate is not None else "")
            )
    else:
        lines.append("--- ENEMY: no sensor readings (enemy not detected) ---")
    if obs.hand:
        lines.append('--- YOUR HAND (play ONE card by its exact card_id, or "remain") ---')
        for c in obs.hand:
            lines.append(
                f'  - {c.id}  "{c.display_name}"  category={c.category.value}'
                f"  priority={c.priority}"
            )
        lines.append(
            'Choose ONE card from your hand by putting its exact card_id in a "card" '
            'field (or omit "card" / use action "remain" to hold). You may only act via '
            "a card in your hand; REMAIN is always legal."
        )
    return "\n".join(lines)


def _fallback_decision(reason: str) -> ModelSOPilotDecision:
    """A REMAIN decision used when the LLM call fails or returns invalid output."""
    return ModelSOPilotDecision(
        action=SOPilotAction.REMAIN,
        action_params={},
        reason_code=SOPilotReasonCode.LLM_FALLBACK,
        confidence=0.0,
        considered_actions=[ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.0)],
        rationale=f"LLM fallback: {reason}",
    )


def _illegal_card_decision(card_id: str, why: str, rationale: str | None) -> ModelSOPilotDecision:
    """A REMAIN decision for an LLM that named a card it cannot legally play.

    Distinct from ``_fallback_decision`` (call/parse failure): the model
    produced a well-formed choice, but it named a card that is not in hand or
    cannot resolve this tick. Honestly logged with the ``LLM_ILLEGAL_CARD``
    reason code so the ledger records the illegal choice rather than laundering
    it into a generic fallback.
    """
    detail = f"LLM illegal card {card_id!r} ({why})"
    return ModelSOPilotDecision(
        action=SOPilotAction.REMAIN,
        action_params={},
        reason_code=SOPilotReasonCode.LLM_ILLEGAL_CARD,
        confidence=0.0,
        considered_actions=[ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.0)],
        rationale=f"{detail}: {rationale}" if rationale else detail,
    )


class LLMPilot:
    """A pilot archetype that consults an LLM for each decision.

    Satisfies ``PilotProtocol`` structurally (single sync ``decide`` method).
    The LLM call is wrapped so any failure degrades to REMAIN rather than
    crashing the match.

    Parameters
    ----------
    client:
        The LLM provider seam (``StubLlmClient`` for tests, ``OpenAICompatibleClient``
        for real play, or a future omnimarket-imported handler adapter).
    persona:
        The persona contract (system prompt + opts) shaping the playstyle.
    exemplar_packs:
        Exemplar packs whose formatted content is appended to the persona
        system prompt (exemplar cross-pollination Phase 0). The pilot renders
        whatever it is given — WHICH packs a pilot sees is experiment config
        (``so run --exemplar-a/-b``, the runner override), never code here.
    """

    def __init__(
        self,
        *,
        client: ProtocolLlmClient,
        persona: Persona,
        exemplar_packs: tuple[ModelSOExemplarPack, ...] = (),
    ) -> None:
        self._client = client
        self._persona = persona
        self._exemplar_packs = exemplar_packs
        # The full system prompt this pilot actually sends: persona doctrine
        # plus the exemplar addendum (empty for a clean pilot). Computed once —
        # deterministic in (persona, packs).
        self._system_prompt = persona.system_prompt + format_exemplar_addendum(exemplar_packs)
        # Set by ``bind_bus`` once the match bus is known. When present, every
        # ``decide`` call routes through the effect so LLM_COMPLETION_REQUESTED /
        # _RESOLVED evidence lands in the ledger; when absent (pure unit tests
        # with no bus) the pilot calls the client directly.
        self._effect: LlmCompletionEffect | None = None

    @classmethod
    def from_persona_id(
        cls,
        *,
        client: ProtocolLlmClient,
        persona_id: str,
        exemplar_packs: tuple[ModelSOExemplarPack, ...] = (),
    ) -> LLMPilot:
        """Construct from a persona id (fail-fast on unknown persona)."""
        return cls(client=client, persona=get_persona(persona_id), exemplar_packs=exemplar_packs)

    @property
    def exemplar_pack_ids(self) -> tuple[str, ...]:
        """The bound exemplar pack ids (the runner's carriage/record cross-check)."""
        return tuple(pack.pack_id for pack in self._exemplar_packs)

    def bind_bus(self, *, emit: Any, match_id: str, correlation_id: UUID) -> None:
        """Wire this pilot's LLM calls to the match bus via ``LlmCompletionEffect``.

        Called by ``MatchRunner`` once per match. Without this, ``decide`` calls
        the client directly and NO evidence events are published — the LLM chip
        in the deck reads 0 (D5). After binding, each decision publishes a
        request + resolved evidence pair through the effect boundary.
        """
        from steel_onslaught.llm.effect import LlmCompletionEffect

        self._effect = LlmCompletionEffect(
            client=self._client,
            match_id=match_id,
            correlation_id=correlation_id,
            emit=emit,
        )

    def decide(self, observation: ModelSOPilotObservation) -> ModelSOPilotDecision:
        """Consult the LLM and return a validated decision, or REMAIN on failure."""
        user_prompt = _serialize_observation(observation)
        try:
            if self._effect is not None:
                # Effect boundary: publishes request + resolved evidence around
                # the client call (the tick/mech identify the subject). The
                # exemplar pack ids ride the request evidence so the ledger
                # records what the prompt carried (replay honesty, Phase 0).
                response = self._effect.complete(
                    tick=observation.tick,
                    mech_id=observation.mech_id,
                    system_prompt=self._system_prompt,
                    user_prompt=user_prompt,
                    exemplar_pack_ids=self.exemplar_pack_ids,
                    persona=self._persona.persona_id,
                    temperature=self._persona.temperature,
                    json_mode=True,
                )
            else:
                response = self._client.complete(
                    system_prompt=self._system_prompt,
                    user_prompt=user_prompt,
                    persona=self._persona.persona_id,
                    temperature=self._persona.temperature,
                    json_mode=True,
                )
        except Exception as exc:
            _LOG.warning("LLM call failed: %s", exc)
            return _fallback_decision(f"{type(exc).__name__}: {exc}")

        return self._parse_response(response, observation)

    def _parse_response(
        self, response: LlmResponse, observation: ModelSOPilotObservation
    ) -> ModelSOPilotDecision:
        """Parse the LLM's JSON text → validated decision, or REMAIN fallback.

        On a card match (``observation.hand`` non-empty) the choice is
        HAND-CONSTRAINED: the model names a card by ``card_id`` (validated
        against the hand — an illegal card is an honestly-logged REMAIN) or an
        intent action (mapped onto an in-hand card). With an empty hand the
        legacy action-vocabulary path runs unchanged.
        """
        try:
            parsed: dict[str, Any] = json.loads(response.text)
        except (json.JSONDecodeError, TypeError) as exc:
            return _fallback_decision(f"malformed JSON: {exc}")

        if observation.hand:
            return self._parse_card_response(parsed, observation)
        return self._parse_legacy_response(parsed, observation)

    def _parse_card_response(
        self, parsed: dict[str, Any], observation: ModelSOPilotObservation
    ) -> ModelSOPilotDecision:
        """Resolve a card-match response against the hand (Phase 1)."""
        rationale = str(parsed.get("rationale", "")) or None
        confidence = float(parsed.get("confidence", 0.5))

        explicit = parsed.get("card")
        if isinstance(explicit, str) and explicit.strip():
            card_id = explicit.strip()
            card = next((c for c in observation.hand if c.id == card_id), None)
            if card is None:
                return _illegal_card_decision(card_id, "not in hand", rationale)
            if not card_is_playable(card, observation):
                return _illegal_card_decision(card_id, "cannot resolve this tick", rationale)
            action, params = resolve_card_to_action(card, observation)
            return ModelSOPilotDecision(
                action=action,
                action_params=params,
                card_id=card_id,
                reason_code=SOPilotReasonCode.LLM_DECISION,
                confidence=confidence,
                considered_actions=[ModelSOConsideredAction(action=action, score=confidence)],
                rationale=rationale,
            )

        # No explicit card: the model named an intent action (the stub personas
        # do this). Map it onto an in-hand card via the shared hand constraint.
        action_str = str(parsed.get("action", "")).strip().lower()
        named_action = _LLM_ACTION_VOCAB.get(action_str)
        if named_action is None:
            return _fallback_decision(f"unknown action {action_str!r}")
        action_params = parsed.get("action_params", {})
        if not isinstance(action_params, dict):
            action_params = {}
        raw = ModelSOPilotDecision(
            action=named_action,
            action_params=action_params,
            reason_code=SOPilotReasonCode.LLM_DECISION,
            confidence=confidence,
            considered_actions=[ModelSOConsideredAction(action=named_action, score=confidence)],
            rationale=rationale,
        )
        return constrain_decision_to_hand(raw, observation)

    def _parse_legacy_response(
        self, parsed: dict[str, Any], observation: ModelSOPilotObservation
    ) -> ModelSOPilotDecision:
        """Parse a non-card-match response against the action vocabulary."""
        action_str = str(parsed.get("action", "")).strip().lower()
        action = _LLM_ACTION_VOCAB.get(action_str)
        if action is None:
            return _fallback_decision(f"unknown action {action_str!r}")

        # Validate against availability (e.g. can't fire a weapon on cooldown).
        allowed = available_actions(observation)
        if action not in allowed:
            return _fallback_decision(f"action {action_str!r} not available this tick")

        action_params = parsed.get("action_params", {})
        if not isinstance(action_params, dict):
            action_params = {}

        # If firing, ensure weapon_id is set — the LLM may omit it (intent: "fire
        # any ready weapon"). Pick a ready, affordable, in-range weapon. Without
        # this, the resolver gets weapon_id="" and drops the shot.
        if action is SOPilotAction.FIRE_WEAPON and "weapon_id" not in action_params:
            # Estimate enemy distance from the latest sensor reading.
            enemy_dist = (
                observation.enemy_observations[-1].distance_estimate
                if observation.enemy_observations
                else float("inf")
            )
            ready = [
                w
                for w in observation.weapons
                if w.cooldown_remaining_ticks == 0
                and observation.boiler.pressure_current >= w.pressure_cost
                and w.range >= enemy_dist
            ]
            if not ready:
                return _fallback_decision("no ready weapon in range")
            # Highest-damage ready weapon that can reach.
            chosen = max(ready, key=lambda w: w.damage)
            action_params["weapon_id"] = chosen.weapon_id

        # If moving, ensure direction is set (the resolver requires it). A
        # MISSING direction is a legal shorthand → default toward_enemy; a
        # PRESENT-but-illegal direction (e.g. the model improvising a compass
        # 'e' when its exemplar carries only prose) is invalid output and falls
        # back — never pass an unrecognized direction to the move resolver,
        # which rejects it as a hard crash.
        if action is SOPilotAction.MOVE:
            if "direction" not in action_params:
                action_params["direction"] = "toward_enemy"
            elif str(action_params["direction"]) not in _LEGAL_MOVE_DIRECTIONS:
                return _fallback_decision(
                    f"illegal move direction {action_params['direction']!r} "
                    f"(expected one of {sorted(_LEGAL_MOVE_DIRECTIONS)})"
                )

        confidence = float(parsed.get("confidence", 0.5))
        rationale = str(parsed.get("rationale", "")) or None

        return ModelSOPilotDecision(
            action=action,
            action_params=action_params,
            reason_code=SOPilotReasonCode.LLM_DECISION,
            confidence=confidence,
            considered_actions=[ModelSOConsideredAction(action=action, score=confidence)],
            rationale=rationale,
        )


__all__ = ["LLMPilot"]
