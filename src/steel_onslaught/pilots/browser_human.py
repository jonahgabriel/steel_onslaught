"""The browser human pilot — the Phase-2 person-vs-AI seam fed by UI ingress.

Where :class:`~steel_onslaught.pilots.human.HumanPilot` blocks on terminal
stdin, ``BrowserHumanPilot`` blocks on a thread-safe queue that a WebSocket
*ingress* fills. The design's canonical shape (docs/plans/2026-07-03-card-system-
design.md, "Person vs AI"): a human is just another PILOT behind the existing
``ProgrammingPilot`` seam — the browser thin-publishes a plan-commit COMMAND, an
ingress handler validates it onto the match, and the blocked ``program`` returns
the committed plan. No bespoke endpoint, no new primitive.

Threading contract
------------------
The synchronous match runs on one thread; the asyncio WebSocket server runs on
another. ``program`` (match thread) sets the current expectation and blocks on
``_committed.get``; ``submit_command`` (server thread) validates an incoming
command against that expectation and, on success, unblocks ``program``. The
queue is thread-safe and the expectation is guarded by a lock. Because the
runner deals every seat's hand — the browser's cue to commit — BEFORE it calls
``program`` on this seat, a command can arrive before the plan phase opens; such
a command is buffered (single-slot) and resolved the instant ``program`` opens.
``program`` clears both the expectation and the buffer on return, so a stale
duplicate never resolves a later round's plan.

Replay honesty is the LLM-completion precedent: the human's committed plan is a
non-deterministic external input recorded as a first-class ``PLAN_COMMITTED``
event. Replay reads the recorded plan; it never re-solicits the browser.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass

from steel_onslaught.cards.program import build_plan, highest_priority_fill
from steel_onslaught.events.card_payloads import ModelSOPlanCommittedPayload
from steel_onslaught.pilots.schemas import (
    ModelSOPilotDecision,
    ModelSOPilotObservation,
)

# The command kind the browser thin-publishes over the WS input lane. Namespaced
# like every other steel_onslaught wire kind so an ingress can route it.
PLAN_COMMAND_KIND = "steel_onslaught.plan_command"


@dataclass(frozen=True)
class _PlanExpectation:
    """What ``submit_command`` validates an incoming command against."""

    seat: str
    free_indices: tuple[int, ...]
    hand_card_ids: tuple[str, ...]


class BrowserHumanPilot:
    """A ``ProgrammingPilot`` whose whole-round plan arrives over UI ingress.

    Register-mode only: the plan phase is async by nature (the engine waits at
    the plan phase), which is exactly the turn-based shape a browser needs — so
    ``decide`` (the per-tick Phase-1 seam) is deliberately unsupported and fails
    fast. ``timeout_seconds`` bounds the block so a match can never hang forever:
    ``None`` waits indefinitely (a real human takes their time); a set value
    falls back to a deterministic highest-priority fill on expiry (honest,
    confidence 0) so an unattended/aborted session still terminates.
    """

    def __init__(self, *, timeout_seconds: float | None = None) -> None:
        self._timeout = timeout_seconds
        self._committed: queue.Queue[ModelSOPlanCommittedPayload] = queue.Queue()
        self._lock = threading.Lock()
        self._expectation: _PlanExpectation | None = None
        # A command that raced in before the plan phase opened (the runner deals
        # every seat's hand — the browser's cue to commit — before it calls
        # program on this seat). Single-slot: a round needs exactly one commit.
        self._pending_raw: object | None = None

    # ------------------------------------------------------------------
    # PilotProtocol — register-mode only
    # ------------------------------------------------------------------

    def decide(self, observation: ModelSOPilotObservation) -> ModelSOPilotDecision:
        raise RuntimeError(
            "BrowserHumanPilot is register-mode only (the plan phase is the "
            "browser's turn-based seam); use HumanPilot for per-tick play"
        )

    # ------------------------------------------------------------------
    # ProgrammingPilot — block on the ingress-fed committed plan
    # ------------------------------------------------------------------

    def program(
        self,
        observation: ModelSOPilotObservation,
        *,
        seat: str,
        free_indices: tuple[int, ...],
    ) -> ModelSOPlanCommittedPayload:
        hand_ids = tuple(card.id for card in observation.hand)
        with self._lock:
            self._drain_committed_locked()
            self._expectation = _PlanExpectation(
                seat=seat, free_indices=free_indices, hand_card_ids=hand_ids
            )
            # Resolve a command that raced in before this phase opened (a valid
            # one enqueues and program returns immediately; an invalid one is
            # dropped — the browser will re-commit against the open phase).
            if self._pending_raw is not None:
                self._try_accept_locked(self._pending_raw)
                self._pending_raw = None
        try:
            return self._committed.get(timeout=self._timeout)
        except queue.Empty:
            # Bounded wait expired with no commit: deterministic honest fill so
            # the match terminates rather than the match thread hanging.
            return build_plan(
                seat=seat,
                free_indices=free_indices,
                ordered_card_ids=highest_priority_fill(observation.hand, free_indices),
                rationale="browser plan timed out; highest-priority fill",
                confidence=0.0,
            )
        finally:
            with self._lock:
                self._expectation = None
                self._pending_raw = None

    # ------------------------------------------------------------------
    # Ingress — validate + accept a browser plan-commit command
    # ------------------------------------------------------------------

    def submit_command(self, command: object) -> str | None:
        """Validate a raw plan-command from the browser; enqueue it on success.

        Returns ``None`` when the command is accepted (``program`` will return
        it) or buffered for an about-to-open plan phase; returns a short
        machine-readable error string (relayed to the client) when the command
        is rejected against an OPEN plan phase. Never raises on malformed input —
        this is a network boundary.
        """
        with self._lock:
            if self._expectation is None:
                # The plan phase has not opened yet (HAND_DEALT precedes program).
                # Buffer the raw command; program resolves it when it opens.
                self._pending_raw = command
                return None
            return self._try_accept_locked(command)

    def _try_accept_locked(self, command: object) -> str | None:
        """Validate + enqueue one command against the OPEN expectation (lock held)."""
        expectation = self._expectation
        assert expectation is not None
        if not isinstance(command, dict):
            return "malformed_command"
        if command.get("kind") not in (None, PLAN_COMMAND_KIND):
            return "wrong_kind"
        if command.get("seat") != expectation.seat:
            return "wrong_seat"

        ordered = _validate_registers(command.get("registers"), expectation)
        if isinstance(ordered, str):
            return ordered  # an error code

        try:
            payload = build_plan(
                seat=expectation.seat,
                free_indices=expectation.free_indices,
                ordered_card_ids=ordered,
                rationale=f"human (browser) committed {len(expectation.free_indices)} register(s)",
                confidence=1.0,
            )
        except ValueError:
            return "malformed_command"
        self._committed.put(payload)
        return None

    def _drain_committed_locked(self) -> None:
        while True:
            try:
                self._committed.get_nowait()
            except queue.Empty:
                return


def _validate_registers(registers: object, expectation: _PlanExpectation) -> tuple[str, ...] | str:
    """Map a raw ``registers`` list to ordered card ids, or return an error code.

    Enforces the ``program`` invariants at the ingress boundary: exactly one
    entry per FREE register (no more, no fewer), and the chosen cards are a
    sub-multiset of the hand (a card may fill two registers only if the hand
    holds two copies). REMAIN is never a card and cannot be programmed.
    """
    if not isinstance(registers, list):
        return "malformed_command"
    by_index: dict[int, str] = {}
    for entry in registers:
        if not isinstance(entry, dict):
            return "malformed_command"
        index = entry.get("register_index")
        card_id = entry.get("card_id")
        if not isinstance(index, int) or not isinstance(card_id, str):
            return "malformed_command"
        if index in by_index:
            return "duplicate_register"
        by_index[index] = card_id

    if set(by_index) != set(expectation.free_indices):
        return "registers_must_cover_free_indices"

    ordered = tuple(by_index[index] for index in expectation.free_indices)
    if not _is_submultiset(ordered, expectation.hand_card_ids):
        return "card_not_in_hand"
    return ordered


def _is_submultiset(chosen: tuple[str, ...], hand: tuple[str, ...]) -> bool:
    """True iff every chosen card id is available in the hand with multiplicity."""
    remaining = list(hand)
    for card_id in chosen:
        if card_id not in remaining:
            return False
        remaining.remove(card_id)
    return True


# A convenience alias for the ingress-routing callable a live server wires in.
PlanCommandSink = Callable[[object], "str | None"]

__all__ = [
    "PLAN_COMMAND_KIND",
    "BrowserHumanPilot",
    "PlanCommandSink",
]
