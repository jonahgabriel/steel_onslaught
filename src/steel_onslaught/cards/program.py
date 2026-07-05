"""Pilot ``program`` seam — card system Phase 2 (RoboRally programmed registers).

Phase 1 pilots answer ``decide(observation) -> one action per tick``. Phase 2
turns the round into a **plan phase**: a seat programs an ORDERED sequence of
registers up front (``PLAN_COMMITTED``), then the execution ticks resolve them
blind. This module owns the ``program`` seam the design mandates
(docs/plans/2026-07-03-card-system-design.md, "Pilot seam"):

    program(observation, *, seat, free_indices) -> ModelSOPlanCommittedPayload

- A pilot MAY implement ``program`` itself (an LLM pilot that reasons over the
  whole hand at once, a human pilot fed by UI ingress). ``program_for_seat``
  dispatches to it when present.
- Every existing ``decide``-only pilot (heuristic, stub) gets ``default_program``
  for free: it realizes the pilot's OWN doctrine one register at a time by
  re-``decide``-ing over a shrinking hand, so the programmed sequence is a
  doctrine-consistent, deterministic function of the plan-phase observation.

Invariants (the register reducer validates the returned plan):
- The plan programs EXACTLY ``free_indices`` — one real card per free register.
  REMAIN is never programmed into a free register (REMAIN is not a card); a
  free register always fires a card. Short-deck / heat-locked registers are the
  reducer's concern, not the programmer's.
- ``len(free_indices) <= len(hand)`` — a seat must hold at least as many cards as
  it has free registers (Phase-2 decks deal ``hand_size >= register_count``).
  Fails loudly otherwise rather than programming a partial round.

Pure and deterministic: no wall-clock, no global randomness, no I/O.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from steel_onslaught.contracts.card import ModelSOCard
from steel_onslaught.events.card_payloads import (
    ModelSOPlanCommittedPayload,
    ModelSOPlanRegister,
)
from steel_onslaught.pilots.schemas import (
    ModelSOPilotObservation,
    PilotProtocol,
    SOPilotAction,
)


class RegisterProgramError(ValueError):
    """A pilot could not produce a well-formed program for its free registers.

    Raised when the seat holds fewer cards than it has free registers to fill —
    a Phase-2 deck must deal ``hand_size >= register_count`` so every free
    register gets a real card (REMAIN is never programmed).
    """


@runtime_checkable
class ProgrammingPilot(Protocol):
    """A pilot that programs a whole round at once (LLM / human seats).

    Optional: ``program_for_seat`` uses this when a pilot implements it, and
    otherwise derives a program from the pilot's per-tick ``decide`` doctrine.
    """

    def program(
        self,
        observation: ModelSOPilotObservation,
        *,
        seat: str,
        free_indices: tuple[int, ...],
    ) -> ModelSOPlanCommittedPayload: ...


def _remove_first(cards: list[ModelSOCard], card_id: str) -> None:
    """Remove the first card whose id is ``card_id`` from ``cards`` in place."""
    for i, card in enumerate(cards):
        if card.id == card_id:
            del cards[i]
            return


def _highest_priority(cards: list[ModelSOCard]) -> ModelSOCard:
    """Deterministic best-remaining card: priority descending, id ascending."""
    return max(cards, key=lambda c: (c.priority, c.id))


def build_plan(
    *,
    seat: str,
    free_indices: tuple[int, ...],
    ordered_card_ids: tuple[str, ...],
    rationale: str | None,
    confidence: float,
) -> ModelSOPlanCommittedPayload:
    """Zip ``free_indices`` with ``ordered_card_ids`` into a PLAN_COMMITTED payload.

    ``ordered_card_ids[i]`` is programmed into register ``free_indices[i]``. The
    two must be the same length (one card per free register). This is the single
    construction site both ``default_program`` and any pilot-supplied ``program``
    can build on.
    """
    if len(ordered_card_ids) != len(free_indices):
        raise RegisterProgramError(
            f"seat {seat!r} plan has {len(ordered_card_ids)} cards for "
            f"{len(free_indices)} free registers {list(free_indices)} — need exactly one each"
        )
    registers = tuple(
        ModelSOPlanRegister(register_index=index, card_id=card_id)
        for index, card_id in zip(free_indices, ordered_card_ids, strict=True)
    )
    return ModelSOPlanCommittedPayload(
        seat=seat,
        registers=registers,
        rationale=rationale,
        confidence=confidence,
    )


def highest_priority_fill(
    hand: tuple[ModelSOCard, ...], free_indices: tuple[int, ...]
) -> tuple[str, ...]:
    """One card id per free register, highest priority first (priority desc, id asc).

    The deterministic total order every non-choosing fill uses — ``default_program``'s
    REMAIN fallback, and the human seats' EOF / timeout fill — so a filled plan is
    reproducible from the plan-phase hand alone. Raises ``RegisterProgramError`` if
    the hand holds fewer cards than there are free registers.
    """
    if len(free_indices) > len(hand):
        raise RegisterProgramError(
            f"hand holds {len(hand)} cards but has {len(free_indices)} free registers "
            f"{list(free_indices)} — a Phase-2 deck must deal hand_size >= register_count"
        )
    pool = list(hand)
    chosen: list[str] = []
    for _index in free_indices:
        card = _highest_priority(pool)
        chosen.append(card.id)
        _remove_first(pool, card.id)
    return tuple(chosen)


def default_program(
    pilot: PilotProtocol,
    observation: ModelSOPilotObservation,
    *,
    seat: str,
    free_indices: tuple[int, ...],
) -> ModelSOPlanCommittedPayload:
    """Derive a round program from a ``decide``-only pilot's own doctrine.

    For each free register in order, the pilot ``decide``s over the CURRENT
    plan-phase observation with the already-programmed cards removed from the
    hand; the card it plays fills that register. When the pilot would REMAIN (no
    playable card of its preferred kind), the highest-priority remaining card
    fills the slot instead — a free register always fires a real card, and the
    hand still shrinks so the next register sees a fresh choice.

    Deterministic: same observation + hand ⇒ same program (``decide`` is pure,
    the fallback is a total order on the remaining cards).
    """
    if len(free_indices) > len(observation.hand):
        raise RegisterProgramError(
            f"seat {seat!r} holds {len(observation.hand)} cards but has "
            f"{len(free_indices)} free registers {list(free_indices)} — a Phase-2 deck "
            f"must deal hand_size >= register_count so every free register gets a card"
        )
    working: list[ModelSOCard] = list(observation.hand)
    chosen: list[str] = []
    rationales: list[str] = []
    confidences: list[float] = []
    for _index in free_indices:
        obs = observation.model_copy(update={"hand": tuple(working)})
        decision = pilot.decide(obs)
        if decision.action is SOPilotAction.REMAIN or decision.card_id is None:
            card = _highest_priority(working)
            card_id = card.id
            confidences.append(decision.confidence)
        else:
            card_id = decision.card_id
            confidences.append(decision.confidence)
            if decision.rationale is not None:
                rationales.append(decision.rationale)
        chosen.append(card_id)
        _remove_first(working, card_id)

    rationale = " | ".join(rationales) if rationales else None
    confidence = sum(confidences) / len(confidences) if confidences else 0.0
    return build_plan(
        seat=seat,
        free_indices=free_indices,
        ordered_card_ids=tuple(chosen),
        rationale=rationale,
        confidence=confidence,
    )


def program_for_seat(
    pilot: PilotProtocol,
    observation: ModelSOPilotObservation,
    *,
    seat: str,
    free_indices: tuple[int, ...],
) -> ModelSOPlanCommittedPayload:
    """Program one seat's round: its own ``program`` if it has one, else the default.

    The dispatcher the runner calls at each plan phase. A pilot that implements
    ``program`` (LLM / human) owns its whole-round reasoning; every other pilot
    gets a doctrine-consistent program derived from ``decide``.
    """
    if isinstance(pilot, ProgrammingPilot):
        return pilot.program(observation, seat=seat, free_indices=free_indices)
    return default_program(pilot, observation, seat=seat, free_indices=free_indices)


__all__ = [
    "ProgrammingPilot",
    "RegisterProgramError",
    "build_plan",
    "default_program",
    "highest_priority_fill",
    "program_for_seat",
]
