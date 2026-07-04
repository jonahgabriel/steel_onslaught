"""Register-execution reducer — card system Phase 2 (RoboRally programmed registers).

Phase 2 turns the per-tick card loop into ROUNDS: every ``round_length`` ticks a
**plan phase** deals a hand and each seat programs an ordered sequence of
registers (``PLAN_COMMITTED``). The following execution ticks resolve register
``k`` for ALL seats **simultaneously**, in priority order — this module is the
pure function that computes that resolution.

Design (docs/plans/2026-07-03-card-system-design.md, Phase 2 + the 2026-07-03
action-economy decision):

- **Priority order, initiative tiebreak, simultaneous resolution.** Within one
  register index, every seat's card fires "at the same time"; the ledger orders
  them by card priority (descending), breaking ties by seat initiative
  (descending), then by seat id (ascending) for total determinism.
- **``register_count`` is CONTRACT DATA** (``ModelSODeck.register_count``), never
  a hardcoded constant — per-chassis action-economy asymmetry stays a YAML-only
  experiment. The global ``round_length`` (how many register slots a round has)
  is passed in; a deck whose ``register_count`` is below it triggers the
  empty-register rule.
- **Empty-register rule (auto-REMAIN).** A register index at or beyond a seat's
  ``register_count`` auto-fills REMAIN, emitted as an explicit ``REGISTER_RESOLVED``
  with ``outcome=AUTO_REMAIN`` and ``fill_reason=SHORT_DECK`` and ``card_id=None``.
- **Heat-lock (repeat-last).** Sustained redline locks a seat's *last* registers,
  counting down from its ``register_count`` and stopping at a floor of ONE free
  register (heat can never reduce a mech to zero agency). A locked register
  repeats the seat's PREVIOUS round program (``outcome=HEAT_LOCKED``), a card the
  pilot could not reprogram this round. This is deliberately DISTINCT from
  auto-REMAIN: a short-deck empty register (``AUTO_REMAIN``, ``card_id=None``) is
  a different ledger fact than a heat-locked repeat (``HEAT_LOCKED``, a real
  repeated ``card_id``), so ledger, river, and replay stay honest about *why* a
  register fired.

This module is a **pure reducer** (contract: ``cards/register_contract.yaml``):
side-effect-free, deterministic, no wall-clock, no global randomness, no I/O.
It COMPUTES the ordered ``REGISTER_RESOLVED`` payloads; the runner publishes them.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from steel_onslaught.cards.actions import action_for_card
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.events.card_payloads import (
    ModelSOPlanCommittedPayload,
    ModelSORegisterResolvedPayload,
    SORegisterFillReason,
    SORegisterOutcome,
)
from steel_onslaught.pilots.schemas import SOPilotAction

# REMAIN is always legal and is NOT a card (design invariant). Auto-REMAIN and
# empty-history heat-locked registers resolve to this action with a null card.
_REMAIN_ACTION = SOPilotAction.REMAIN.value
_REMAIN_PRIORITY = 0


class RegisterPlanError(ValueError):
    """A committed plan is malformed for the seat's register configuration.

    Raised when a plan does not program exactly the seat's FREE (unlocked,
    in-range) registers — e.g. it omits a free register, or programs a register
    that is locked, out of range, or duplicated. Fail-fast: a well-formed pilot
    always programs exactly its free registers.
    """


class RegisterReplayDriftError(AssertionError):
    """A re-computed register resolution diverged from the recorded ledger.

    Raised by :func:`verify_register_replay` when replaying the recorded
    ``PLAN_COMMITTED`` events through this reducer does NOT reproduce the
    recorded ``REGISTER_RESOLVED`` sequence byte-for-byte — the loud failure the
    design mandates (a card contract's priority changed under a recorded match,
    or the resolution algorithm drifted). Replays never silently re-fold with
    different mechanics.
    """


def heat_locked_indices(lock_depth: int, register_count: int) -> frozenset[int]:
    """Register indices locked by sustained redline heat, with a floor of ONE free.

    Locks accrue from the LAST register backward (``register_count - 1`` first,
    then ``- 2`` …) — RoboRally's rule adapted. The lock count is capped at
    ``register_count - 1`` so at least one register always stays free: chassis
    asymmetry plus heat can never reduce a mech to zero agency (design
    "Heat-lock interaction", 2026-07-03).

    Args:
        lock_depth:     How many registers sustained heat is trying to lock
                        (``0`` = none). Clamped to ``[0, register_count - 1]``.
        register_count: The seat's contract register count (never hardcoded).

    Returns:
        The set of locked register indices (a suffix of ``range(register_count)``).
    """
    if register_count < 1:
        raise ValueError(f"register_count must be >= 1, got {register_count}")
    capped = min(max(lock_depth, 0), register_count - 1)  # floor of one free register
    return frozenset(range(register_count - capped, register_count))


def free_register_indices(register_count: int, lock_depth: int) -> tuple[int, ...]:
    """A seat's FREE (unlocked, in-range) register indices at a given lock depth.

    The complement of :func:`heat_locked_indices` within ``range(register_count)``
    — the registers the pilot programs this round (the plan must cover EXACTLY
    these). Always non-empty (heat-lock floors at one free register), so a seat is
    never programmed to zero agency.
    """
    locked = heat_locked_indices(lock_depth, register_count)
    return tuple(k for k in range(register_count) if k not in locked)


class ModelSOSeatResolutionContext(BaseModel):
    """Everything the reducer needs to resolve ONE seat's registers this round.

    All fields are ledger-derivable (deck contract, folded heat state, prior
    ``PLAN_COMMITTED``), so the replay fold reconstructs each context identically
    and the resolution is a pure function of the recorded event stream.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    seat: str
    register_count: int = Field(ge=1, description="From the deck contract — never hardcoded.")
    initiative: int = Field(
        ge=0, description="Priority-tie tiebreak (chassis agility + boiler); higher acts first."
    )
    lock_depth: int = Field(
        default=0, ge=0, description="Registers sustained redline is locking this round."
    )
    plan: ModelSOPlanCommittedPayload = Field(
        description="This round's committed program (its FREE registers)."
    )
    previous_plan: ModelSOPlanCommittedPayload | None = Field(
        default=None, description="Last round's program — the source for heat-lock repeat-last."
    )

    def _card_at(self, payload: ModelSOPlanCommittedPayload | None, index: int) -> str | None:
        if payload is None:
            return None
        for register in payload.registers:
            if register.register_index == index:
                return register.card_id
        return None

    def locked_indices(self) -> frozenset[int]:
        """This seat's heat-locked register indices (floor of one free register)."""
        return heat_locked_indices(self.lock_depth, self.register_count)

    def _validate_plan_covers_free_registers(self) -> None:
        """Fail loudly unless the plan programs EXACTLY the seat's free registers.

        Free registers = in-range (``< register_count``) and not heat-locked. A
        locked register is NOT programmed this round (it repeats last); an
        out-of-range register auto-REMAINs. Anything else is a malformed plan.
        """
        locked = self.locked_indices()
        expected = {k for k in range(self.register_count) if k not in locked}
        programmed = [r.register_index for r in self.plan.registers]
        seen = set(programmed)
        if len(programmed) != len(seen):
            raise RegisterPlanError(
                f"seat {self.seat!r} plan programs a register more than once: {sorted(programmed)}"
            )
        if seen != expected:
            raise RegisterPlanError(
                f"seat {self.seat!r} plan must program exactly its free registers "
                f"{sorted(expected)} (register_count={self.register_count}, "
                f"locked={sorted(locked)}); got {sorted(seen)}"
            )


def _resolve_one(
    ctx: ModelSOSeatResolutionContext, index: int, cards: CardRegistry
) -> tuple[str | None, str, int, SORegisterOutcome, SORegisterFillReason | None]:
    """Resolve seat ``ctx`` at register ``index`` -> (card_id, action, priority, outcome, fill).

    The three mutually-exclusive cases, in precedence order:
      1. ``index >= register_count`` -> AUTO_REMAIN (short deck).
      2. ``index`` heat-locked      -> HEAT_LOCKED, repeating last round's card.
      3. otherwise (free register)  -> RESOLVED, playing this round's card.
    """
    # 1. Empty-register rule: beyond this seat's contract register_count.
    if index >= ctx.register_count:
        return (
            None,
            _REMAIN_ACTION,
            _REMAIN_PRIORITY,
            SORegisterOutcome.AUTO_REMAIN,
            (SORegisterFillReason.SHORT_DECK),
        )

    # 2. Heat-lock: repeat the previous round's program for this register.
    if index in ctx.locked_indices():
        prev_card_id = ctx._card_at(ctx.previous_plan, index)
        if prev_card_id is None:
            # Locked, but no prior program to repeat (first round, or the slot was
            # itself locked/empty last round). Honest HEAT_LOCKED with no card —
            # still DISTINCT from a short-deck AUTO_REMAIN by its outcome enum.
            return None, _REMAIN_ACTION, _REMAIN_PRIORITY, SORegisterOutcome.HEAT_LOCKED, None
        card = cards.require(prev_card_id)
        return (
            prev_card_id,
            action_for_card(card).value,
            card.priority,
            SORegisterOutcome.HEAT_LOCKED,
            None,
        )

    # 3. Free register: play this round's committed card.
    card_id = ctx._card_at(ctx.plan, index)
    if card_id is None:  # pragma: no cover - guarded by _validate_plan_covers_free_registers
        raise RegisterPlanError(f"seat {ctx.seat!r} free register {index} is unprogrammed")
    card = cards.require(card_id)
    return card_id, action_for_card(card).value, card.priority, SORegisterOutcome.RESOLVED, None


def resolve_register(
    contexts: tuple[ModelSOSeatResolutionContext, ...],
    index: int,
    cards: CardRegistry,
) -> tuple[ModelSORegisterResolvedPayload, ...]:
    """Resolve register ``index`` for ALL seats simultaneously, in priority order.

    Every seat's register ``index`` fires "at the same time"; the returned tuple
    is the deterministic execution order: card priority DESCENDING, ties broken
    by seat ``initiative`` descending, then seat id ascending. ``priority_rank``
    is each seat's 0-based position in that order (0 = resolves first).
    """
    resolved: list[
        tuple[
            ModelSOSeatResolutionContext,
            str | None,
            str,
            int,
            SORegisterOutcome,
            SORegisterFillReason | None,
        ]
    ] = []
    for ctx in contexts:
        card_id, action, priority, outcome, fill = _resolve_one(ctx, index, cards)
        resolved.append((ctx, card_id, action, priority, outcome, fill))

    # Simultaneous resolution ordered by (priority desc, initiative desc, seat asc).
    resolved.sort(key=lambda r: (-r[3], -r[0].initiative, r[0].seat))

    return tuple(
        ModelSORegisterResolvedPayload(
            seat=ctx.seat,
            register_index=index,
            card_id=card_id,
            action=action,
            outcome=outcome,
            priority=priority,
            priority_rank=rank,
            fill_reason=fill,
        )
        for rank, (ctx, card_id, action, priority, outcome, fill) in enumerate(resolved)
    )


def resolve_round(
    contexts: tuple[ModelSOSeatResolutionContext, ...],
    round_length: int,
    cards: CardRegistry,
) -> tuple[ModelSORegisterResolvedPayload, ...]:
    """Resolve a whole round: every register index ``0..round_length-1`` in order.

    Registers resolve sequentially (register 0 fully, then register 1, …); within
    each register all seats resolve simultaneously in priority order
    (:func:`resolve_register`). The returned tuple is the canonical
    ``REGISTER_RESOLVED`` ledger order for the round.

    Every seat's plan is validated up front (fail-fast on a malformed plan). The
    result is a pure, deterministic function of ``(contexts, round_length, card
    contracts)`` — the property the replay-honesty check relies on.
    """
    if round_length < 1:
        raise ValueError(f"round_length must be >= 1, got {round_length}")
    for ctx in contexts:
        ctx._validate_plan_covers_free_registers()
    out: list[ModelSORegisterResolvedPayload] = []
    for index in range(round_length):
        out.extend(resolve_register(contexts, index, cards))
    return tuple(out)


class RegisterExecutionReducer:
    """ONEX reducer handler (contract: ``cards/register_contract.yaml``).

    A thin, stateless facade over this module's pure resolution functions so the
    node contract has an importable handler class (mirroring ``DealerCompute`` /
    ``MatchStateFold``). All logic lives in the free functions; this class merely
    binds the shipped :class:`CardRegistry` and exposes the reducer surface.
    """

    def __init__(self, cards: CardRegistry | None = None) -> None:
        self._cards = cards if cards is not None else CardRegistry.load()

    def resolve_round(
        self, contexts: tuple[ModelSOSeatResolutionContext, ...], round_length: int
    ) -> tuple[ModelSORegisterResolvedPayload, ...]:
        """Resolve a full round — see :func:`resolve_round`."""
        return resolve_round(contexts, round_length, self._cards)

    def verify_replay(
        self,
        recorded: tuple[ModelSORegisterResolvedPayload, ...],
        contexts: tuple[ModelSOSeatResolutionContext, ...],
        round_length: int,
    ) -> None:
        """Replay-honesty gate — see :func:`verify_register_replay`."""
        verify_register_replay(recorded, contexts, round_length, self._cards)


class ModelSORoundResolution(BaseModel):
    """One resolved round: the contexts the reducer folded + the emitted rows.

    Captured by the runner for every plan phase it drives (the actual runtime
    contexts, never hand-constructed), so a real match can be replay-verified at
    the register layer: re-running the pure reducer over ``contexts`` must
    reproduce ``resolved`` byte-for-byte (:func:`verify_register_replay_over_rounds`).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    round_index: int = Field(ge=0)
    round_length: int = Field(ge=1)
    contexts: tuple[ModelSOSeatResolutionContext, ...]
    resolved: tuple[ModelSORegisterResolvedPayload, ...]


def verify_register_replay_over_rounds(
    rounds: tuple[ModelSORoundResolution, ...],
    cards: CardRegistry,
) -> None:
    """Replay-honesty gate over a whole match's rounds (the runtime hard gate).

    For every round the runner drove, re-run the pure reducer over the exact
    contexts it used and assert the recomputed ``REGISTER_RESOLVED`` sequence
    matches what the match emitted — byte-for-byte, in order. Any drift (a card
    priority edited under a recorded match, a resolution-order change) raises
    :class:`RegisterReplayDriftError` LOUDLY. This is the register-layer analogue
    of ``verify_replay_validity`` for match state: proven on the recorded plans
    of a REAL match, not on hand-built fixtures.
    """
    for record in rounds:
        verify_register_replay(record.resolved, record.contexts, record.round_length, cards)


def verify_register_replay(
    recorded: tuple[ModelSORegisterResolvedPayload, ...],
    contexts: tuple[ModelSOSeatResolutionContext, ...],
    round_length: int,
    cards: CardRegistry,
) -> None:
    """Replay-honesty gate: re-derive the round and assert it matches ``recorded``.

    The recorded ``REGISTER_RESOLVED`` sequence must reconstruct **byte-identical**
    when the recorded ``PLAN_COMMITTED`` plans (carried on ``contexts``) are re-run
    through this reducer against the current card contracts. Any divergence —
    a card's priority edited after the match, a different resolution order, a
    changed outcome — raises :class:`RegisterReplayDriftError` LOUDLY rather than
    silently re-folding with different mechanics (design "Replay honesty").
    """
    recomputed = resolve_round(contexts, round_length, cards)
    if recomputed != recorded:
        raise RegisterReplayDriftError(
            "register-plan replay drift: re-resolving the recorded plans did not reproduce "
            f"the recorded REGISTER_RESOLVED sequence (recorded {len(recorded)} rows, "
            f"recomputed {len(recomputed)} rows). The card contracts or the resolution "
            "algorithm changed under a recorded match."
        )
