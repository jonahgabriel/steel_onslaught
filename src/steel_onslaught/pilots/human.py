"""The human pilot — `so play`'s interactive terminal archetype.

Implements ``PilotProtocol.decide(observation) -> ModelSOPilotDecision`` by
prompting a human at the terminal. The synchronous match loop blocks on
``decide`` exactly as it does for every other pilot, so a human-seat match
records a completely normal ledger — no bridge, no async input lane (the card
doc's "CLI human pilot is a Phase-1-compatible quick path").

Legality is the SAME surface the LLM pilot gets, enforced mechanically:

- On a card match the human may only play a card that is IN HAND and
  *playable this tick* (``card_is_playable`` — the exact gate behind
  ``hand_constrained_actions``). REMAIN is always legal and is not a card.
  Unlike the LLM (whose illegal pick is honestly logged as an
  ``LLM_ILLEGAL_CARD`` REMAIN), an interactive human gets re-prompted — the
  terminal can push back where a completion cannot — so an illegal choice
  never reaches the ledger at all.
- On a non-card match the choice is validated against
  ``available_actions(observation)`` — the same availability the LLM path
  checks before accepting an action.

Prompts and menus go to *stderr* (the CLI renderer owns stdout; same-seed
stdout byte-identity is a repo invariant). Input defaults to ``sys.stdin`` so
piped/scripted play works: when the stream is exhausted (EOF) every remaining
tick degrades to an honestly-labelled ``HUMAN_FALLBACK`` REMAIN — mirroring
the LLM pilot's never-crash-the-match discipline — and the match runs to its
normal termination.
"""

from __future__ import annotations

import sys
from typing import TextIO

from steel_onslaught.cards.play import card_is_playable, resolve_card_to_action
from steel_onslaught.cards.program import build_plan
from steel_onslaught.contracts.card import ModelSOCard
from steel_onslaught.events.card_payloads import ModelSOPlanCommittedPayload
from steel_onslaught.pilots.schemas import (
    ModelSOConsideredAction,
    ModelSOPilotDecision,
    ModelSOPilotObservation,
    SOPilotAction,
    SOPilotReasonCode,
    available_actions,
)

# What the human may type on a non-card match (a hand constrains card matches
# instead). Mirrors the LLM action vocabulary: the exotic actions
# (module/emergency/disengage) stay off the menu on both surfaces.
_MOVE_DIRECTIONS = {"toward": "toward_enemy", "away": "defensive"}


def _remove_first(cards: list[ModelSOCard], card_id: str) -> None:
    """Remove the first card whose id is ``card_id`` from ``cards`` in place."""
    for i, card in enumerate(cards):
        if card.id == card_id:
            del cards[i]
            return


def _decision(
    action: SOPilotAction,
    params: dict[str, object],
    *,
    card_id: str | None,
    reason_code: SOPilotReasonCode,
    rationale: str,
) -> ModelSOPilotDecision:
    considered = [ModelSOConsideredAction(action=action, score=1.0)]
    if action is not SOPilotAction.REMAIN:
        considered.append(ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.0))
    return ModelSOPilotDecision(
        action=action,
        action_params=dict(params),
        card_id=card_id,
        reason_code=reason_code,
        confidence=1.0,
        considered_actions=considered,
        rationale=rationale,
    )


def _eof_fallback() -> ModelSOPilotDecision:
    """REMAIN for a tick whose input never arrived (stream closed).

    Honestly labelled ``HUMAN_FALLBACK`` — never recorded as a decision the
    human made. Confidence 0: nobody chose this.
    """
    return ModelSOPilotDecision(
        action=SOPilotAction.REMAIN,
        action_params={},
        reason_code=SOPilotReasonCode.HUMAN_FALLBACK,
        confidence=0.0,
        considered_actions=[ModelSOConsideredAction(action=SOPilotAction.REMAIN, score=0.0)],
        rationale="human input stream closed (EOF); holding",
    )


class HumanPilot:
    """A pilot archetype driven by interactive terminal input.

    Satisfies ``PilotProtocol`` structurally (single sync ``decide`` method).
    Streams are injectable for scripted tests; the defaults resolve lazily so
    a ``CliRunner``-patched ``sys.stdin`` is honored.
    """

    def __init__(
        self,
        *,
        input_stream: TextIO | None = None,
        output_stream: TextIO | None = None,
    ) -> None:
        self._input = input_stream
        self._output = output_stream
        self._eof = False

    # ------------------------------------------------------------------
    # I/O plumbing
    # ------------------------------------------------------------------

    def _in(self) -> TextIO:
        return self._input if self._input is not None else sys.stdin

    def _say(self, line: str) -> None:
        out = self._output if self._output is not None else sys.stderr
        out.write(line + "\n")
        out.flush()

    def _read_line(self, prompt: str) -> str | None:
        """One stripped input line, or ``None`` at EOF (stream exhausted)."""
        self._say(prompt)
        line = self._in().readline()
        if line == "":
            self._eof = True
            return None
        return line.strip()

    # ------------------------------------------------------------------
    # Observation rendering (human-readable; stderr only)
    # ------------------------------------------------------------------

    def _show_observation(self, obs: ModelSOPilotObservation) -> None:
        b = obs.boiler
        self._say(
            f"--- tick {obs.tick} · {obs.mech_id} · hp {obs.hp_percent:.0f}% · "
            f"mode {obs.current_mode} · pos ({obs.position.x},{obs.position.y}) ---"
        )
        self._say(
            f"boiler: pressure {b.pressure_current}/{b.pressure_maximum}  "
            f"heat {b.heat_current}/{b.heat_rupture_threshold}  redline: {b.status_redline}"
        )
        for w in obs.weapons:
            state = (
                "ready"
                if w.cooldown_remaining_ticks == 0
                else f"cooldown {w.cooldown_remaining_ticks}t"
            )
            self._say(
                f"  weapon {w.weapon_id}: dmg {w.damage} rng {w.range} "
                f"cost {w.pressure_cost} [{state}]"
            )
        if obs.enemy_observations:
            newest = obs.enemy_observations[-1]
            self._say(
                f"enemy: distance ~{newest.distance_estimate:.1f} "
                f"(confidence {newest.confidence:.2f})"
            )
        else:
            self._say("enemy: no sensor reading")

    def _show_hand(self, hand: tuple[ModelSOCard, ...], obs: ModelSOPilotObservation) -> None:
        self._say("hand (REMAIN is always legal and is not a card):")
        for index, card in enumerate(hand, start=1):
            playable = card_is_playable(card, obs)
            marker = "playable" if playable else "NOT PLAYABLE this tick"
            self._say(
                f'  {index}. {card.id}  "{card.display_name}"  '
                f"category={card.category.value} priority={card.priority}  [{marker}]"
            )

    # ------------------------------------------------------------------
    # PilotProtocol
    # ------------------------------------------------------------------

    def decide(self, observation: ModelSOPilotObservation) -> ModelSOPilotDecision:
        """Prompt the human for this tick's action (legality-enforced)."""
        if self._eof:
            return _eof_fallback()
        self._show_observation(observation)
        if observation.hand:
            return self._decide_card(observation)
        return self._decide_legacy(observation)

    # ------------------------------------------------------------------
    # Register match (Phase 2): program a whole round at the plan phase
    # ------------------------------------------------------------------

    def program(
        self,
        observation: ModelSOPilotObservation,
        *,
        seat: str,
        free_indices: tuple[int, ...],
    ) -> ModelSOPlanCommittedPayload:
        """Program the seat's FREE registers by prompting for one card each.

        The Phase-2 human seam (``ProgrammingPilot``): instead of the per-tick
        ``decide`` loop, the plan phase asks the human to assign one card to
        every free register, in register order, up front — the same whole-round
        commit an LLM ``program`` produces and the browser ``HumanPilot`` will
        drive over UI ingress. Resolution is blind, so playability-this-tick is
        NOT the gate here (a register that cannot pay at resolution simply voids
        — the runner's concern, not the programmer's); the only constraint is
        that each free register gets a real card in hand (REMAIN is never
        programmed into a free register).

        On EOF (piped/scripted play exhausted) the remaining registers fill
        deterministically with the highest-priority cards left in hand and the
        plan is honestly labelled ``HUMAN_FALLBACK`` — mirroring ``decide``'s
        never-crash-the-round discipline, so a scripted session still commits a
        well-formed plan and the match runs to termination.
        """
        if self._eof:
            return self._program_fallback(seat, free_indices, list(observation.hand))

        self._show_observation(observation)
        self._say(
            f"PLAN PHASE — program {len(free_indices)} free register(s) "
            f"{list(free_indices)} (blind resolution; one card each, REMAIN is not a card):"
        )
        working: list[ModelSOCard] = list(observation.hand)
        chosen: list[str] = []
        for position, register_index in enumerate(free_indices):
            self._show_register_options(register_index, working)
            card = self._prompt_register_card(register_index, working)
            if card is None:
                # EOF mid-plan: deterministically fill the rest and commit.
                remaining = free_indices[position:]
                tail = self._program_fallback(seat, remaining, working)
                return build_plan(
                    seat=seat,
                    free_indices=free_indices,
                    ordered_card_ids=tuple(chosen) + tuple(r.card_id for r in tail.registers),
                    rationale="human input stream closed (EOF); highest-priority fill",
                    confidence=0.0,
                )
            chosen.append(card.id)
            _remove_first(working, card.id)
        return build_plan(
            seat=seat,
            free_indices=free_indices,
            ordered_card_ids=tuple(chosen),
            rationale=f"human programmed {len(free_indices)} register(s)",
            confidence=1.0,
        )

    def _show_register_options(self, register_index: int, working: list[ModelSOCard]) -> None:
        self._say(f"register {register_index} — cards remaining in hand:")
        for index, card in enumerate(working, start=1):
            self._say(
                f'  {index}. {card.id}  "{card.display_name}"  '
                f"category={card.category.value} priority={card.priority}"
            )

    def _prompt_register_card(
        self, register_index: int, working: list[ModelSOCard]
    ) -> ModelSOCard | None:
        """One in-hand card for ``register_index``, or ``None`` at EOF."""
        while True:
            line = self._read_line(f"register {register_index}> card # / card_id")
            if line is None:
                return None
            card = self._card_for(line, tuple(working))
            if card is None:
                self._say(f"! {line!r} is not in the remaining hand — pick a listed card # or id")
                continue
            return card

    def _program_fallback(
        self,
        seat: str,
        free_indices: tuple[int, ...],
        working: list[ModelSOCard],
    ) -> ModelSOPlanCommittedPayload:
        """Deterministic plan: highest-priority remaining card per free register.

        Priority descending, id ascending — the same total order
        ``cards.program`` uses, so a fallback plan is reproducible from the
        plan-phase hand alone. Confidence 0: nobody chose this (EOF fill).
        """
        pool = list(working)
        chosen: list[str] = []
        for _index in free_indices:
            card = max(pool, key=lambda c: (c.priority, c.id))
            chosen.append(card.id)
            _remove_first(pool, card.id)
        return build_plan(
            seat=seat,
            free_indices=free_indices,
            ordered_card_ids=tuple(chosen),
            rationale="human seat: highest-priority fill (EOF)",
            confidence=0.0,
        )

    # ------------------------------------------------------------------
    # Card match: hand-constrained, same gate as the LLM pilot
    # ------------------------------------------------------------------

    def _decide_card(self, obs: ModelSOPilotObservation) -> ModelSOPilotDecision:
        self._show_hand(obs.hand, obs)
        while True:
            line = self._read_line("play> card # / card_id / remain")
            if line is None:
                return _eof_fallback()
            if line == "" or line.lower() in {"remain", "r"}:
                return _decision(
                    SOPilotAction.REMAIN,
                    {},
                    card_id=None,
                    reason_code=SOPilotReasonCode.HUMAN_DECISION,
                    rationale=f"human: {line or 'remain'}",
                )
            card = self._card_for(line, obs.hand)
            if card is None:
                self._say(f"! {line!r} is not in hand — pick a listed card # or id")
                continue
            if not card_is_playable(card, obs):
                # The same in-hand legality the LLM pilot gets: an unplayable
                # card cannot resolve this tick. The human is re-prompted where
                # the LLM would be logged as LLM_ILLEGAL_CARD.
                self._say(f"! {card.id} cannot resolve this tick — pick another or remain")
                continue
            action, params = resolve_card_to_action(card, obs)
            return _decision(
                action,
                dict(params),
                card_id=card.id,
                reason_code=SOPilotReasonCode.HUMAN_DECISION,
                rationale=f"human: {line}",
            )

    @staticmethod
    def _card_for(token: str, hand: tuple[ModelSOCard, ...]) -> ModelSOCard | None:
        if token.isdigit():
            index = int(token)
            if 1 <= index <= len(hand):
                return hand[index - 1]
            return None
        return next((card for card in hand if card.id == token), None)

    # ------------------------------------------------------------------
    # Non-card match: available_actions-constrained (the LLM's same check)
    # ------------------------------------------------------------------

    def _decide_legacy(self, obs: ModelSOPilotObservation) -> ModelSOPilotDecision:
        allowed = available_actions(obs)
        menu = ["remain", "move toward|away"]
        if SOPilotAction.FIRE_WEAPON in allowed:
            menu.append("fire [weapon_id]")
        if SOPilotAction.SWITCH_MODE in allowed:
            menu.append("switch <mode>")
        menu.append("vent")
        self._say("actions: " + " · ".join(menu))
        while True:
            line = self._read_line("act>")
            if line is None:
                return _eof_fallback()
            decision = self._parse_legacy(line, obs, allowed)
            if decision is not None:
                return decision

    def _parse_legacy(
        self,
        line: str,
        obs: ModelSOPilotObservation,
        allowed: frozenset[SOPilotAction],
    ) -> ModelSOPilotDecision | None:
        """One parsed+validated decision, or ``None`` to re-prompt."""
        tokens = line.lower().split()
        verb = tokens[0] if tokens else "remain"
        rationale = f"human: {line or 'remain'}"

        if verb in {"remain", "r"}:
            return _decision(
                SOPilotAction.REMAIN,
                {},
                card_id=None,
                reason_code=SOPilotReasonCode.HUMAN_DECISION,
                rationale=rationale,
            )
        if verb == "vent":
            return _decision(
                SOPilotAction.VENT,
                {},
                card_id=None,
                reason_code=SOPilotReasonCode.HUMAN_DECISION,
                rationale=rationale,
            )
        if verb == "move":
            direction_token = tokens[1] if len(tokens) > 1 else "toward"
            direction = _MOVE_DIRECTIONS.get(direction_token)
            if direction is None:
                self._say("! move takes 'toward' or 'away'")
                return None
            return _decision(
                SOPilotAction.MOVE,
                {"direction": direction},
                card_id=None,
                reason_code=SOPilotReasonCode.HUMAN_DECISION,
                rationale=rationale,
            )
        if verb == "fire":
            if SOPilotAction.FIRE_WEAPON not in allowed:
                self._say("! fire_weapon is not available this tick (no ready, affordable weapon)")
                return None
            weapon_id = self._pick_weapon(tokens[1] if len(tokens) > 1 else None, obs)
            if weapon_id is None:
                return None
            return _decision(
                SOPilotAction.FIRE_WEAPON,
                {"weapon_id": weapon_id},
                card_id=None,
                reason_code=SOPilotReasonCode.HUMAN_DECISION,
                rationale=rationale,
            )
        if verb == "switch":
            if SOPilotAction.SWITCH_MODE not in allowed:
                self._say("! switch_mode is not available (mode lock active)")
                return None
            if len(tokens) < 2:
                self._say("! switch takes a target mode, e.g. 'switch assault'")
                return None
            return _decision(
                SOPilotAction.SWITCH_MODE,
                {"target_mode": tokens[1]},
                card_id=None,
                reason_code=SOPilotReasonCode.HUMAN_DECISION,
                rationale=rationale,
            )
        self._say(f"! unknown action {verb!r}")
        return None

    def _pick_weapon(self, named: str | None, obs: ModelSOPilotObservation) -> str | None:
        """A ready+affordable weapon id, or ``None`` (with a message) to re-prompt."""
        ready = [
            w
            for w in obs.weapons
            if w.cooldown_remaining_ticks == 0 and obs.boiler.pressure_current >= w.pressure_cost
        ]
        if named is not None:
            match = next((w for w in ready if w.weapon_id == named), None)
            if match is None:
                self._say(f"! weapon {named!r} is not ready/affordable this tick")
                return None
            return match.weapon_id
        # Unnamed: the LLM path's pick — highest-damage ready weapon that can
        # reach the newest distance estimate (fall back to any ready weapon
        # when there is no reading; the runner validates range at resolution).
        enemy_distance = (
            obs.enemy_observations[-1].distance_estimate if obs.enemy_observations else None
        )
        in_range = (
            [w for w in ready if enemy_distance is not None and w.range >= enemy_distance]
            if enemy_distance is not None
            else ready
        )
        pool = in_range or ready
        if not pool:
            self._say("! no ready, affordable weapon")
            return None
        return max(pool, key=lambda w: w.damage).weapon_id


__all__ = ["HumanPilot"]
