"""Register-execution reducer — card system Phase 2 (RoboRally programmed registers).

Covers the design contract (docs/plans/2026-07-03-card-system-design.md, Phase 2
+ the 2026-07-03 action-economy decision):

- priority-descending resolution, initiative tiebreak, simultaneous per register;
- heat-lock (repeat-last) counting down from the seat's contract register_count
  with a FLOOR of one free register;
- empty registers auto-fill REMAIN, observably DISTINCT from heat-lock repeat-last;
- ``register_count`` sourced from the deck CONTRACT, never hardcoded;
- byte-identical replay + loud drift failure.
"""

from __future__ import annotations

import pytest

from steel_onslaught.cards.registers import (
    ModelSOSeatResolutionContext,
    RegisterPlanError,
    RegisterReplayDriftError,
    heat_locked_indices,
    resolve_register,
    resolve_round,
    verify_register_replay,
)
from steel_onslaught.cards.registry import CardRegistry, DeckRegistry
from steel_onslaught.events.card_payloads import (
    ModelSOPlanCommittedPayload,
    ModelSOPlanRegister,
    SORegisterFillReason,
    SORegisterOutcome,
)

# Real shipped cards + their priorities (contracts_data/cards/*.yaml):
_FIRE_PRIMARY = "card.attack.fire_primary"  # priority 600
_FIRE_SECONDARY = "card.attack.fire_secondary"  # priority 550
_ADVANCE = "card.movement.advance"  # priority 400
_REPOSITION = "card.movement.reposition"  # priority 380
_VENT = "card.vent.emergency_vent"  # priority 200


@pytest.fixture(scope="module")
def cards() -> CardRegistry:
    return CardRegistry.load()


def _plan(
    seat: str, mapping: dict[int, str], *, confidence: float = 0.8
) -> ModelSOPlanCommittedPayload:
    """A committed plan programming register-index -> card_id (free registers)."""
    return ModelSOPlanCommittedPayload(
        seat=seat,
        registers=tuple(
            ModelSOPlanRegister(register_index=i, card_id=cid) for i, cid in sorted(mapping.items())
        ),
        rationale=None,
        confidence=confidence,
    )


def _ctx(
    seat: str,
    mapping: dict[int, str],
    *,
    register_count: int = 5,
    initiative: int = 100,
    lock_depth: int = 0,
    previous: dict[int, str] | None = None,
) -> ModelSOSeatResolutionContext:
    return ModelSOSeatResolutionContext(
        seat=seat,
        register_count=register_count,
        initiative=initiative,
        lock_depth=lock_depth,
        plan=_plan(seat, mapping),
        previous_plan=_plan(seat, previous) if previous is not None else None,
    )


# ---------------------------------------------------------------------------
# heat_locked_indices — floor of one free register
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_heat_lock_none_when_lock_depth_zero() -> None:
    assert heat_locked_indices(0, 5) == frozenset()


@pytest.mark.unit
def test_heat_lock_locks_from_the_last_register_backward() -> None:
    # RoboRally rule: register 5 (index 4) locks first, then 4 (index 3) …
    assert heat_locked_indices(1, 5) == frozenset({4})
    assert heat_locked_indices(2, 5) == frozenset({3, 4})
    assert heat_locked_indices(3, 5) == frozenset({2, 3, 4})


@pytest.mark.unit
def test_heat_lock_floors_at_one_free_register() -> None:
    # register_count=5: even lock_depth 5 or 99 leaves register 0 free (floor 1).
    assert heat_locked_indices(5, 5) == frozenset({1, 2, 3, 4})
    assert heat_locked_indices(99, 5) == frozenset({1, 2, 3, 4})
    assert 0 not in heat_locked_indices(99, 5)


@pytest.mark.unit
def test_heat_lock_floor_respects_contract_register_count_not_global_five() -> None:
    # A short-register deck (register_count=4): floor still one free register.
    assert heat_locked_indices(99, 4) == frozenset({1, 2, 3})
    assert heat_locked_indices(99, 1) == frozenset()  # a single register can never lock


@pytest.mark.unit
def test_heat_lock_rejects_zero_register_count() -> None:
    with pytest.raises(ValueError, match="register_count must be >= 1"):
        heat_locked_indices(0, 0)


# ---------------------------------------------------------------------------
# Priority order, initiative tiebreak, simultaneous resolution
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_register_resolves_priority_descending(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _VENT})  # priority 200
    b = _ctx("b", {0: _FIRE_PRIMARY})  # priority 600
    resolved = resolve_register((a, b), 0, cards)
    # Simultaneous: both seats present; higher priority resolves first.
    assert [r.seat for r in resolved] == ["b", "a"]
    assert [r.priority_rank for r in resolved] == [0, 1]
    assert resolved[0].priority == 600
    assert resolved[1].priority == 200


@pytest.mark.unit
def test_initiative_breaks_priority_ties(cards: CardRegistry) -> None:
    # Both play the SAME card (priority 600) — initiative decides who fires first.
    a = _ctx("a", {0: _FIRE_PRIMARY}, initiative=10)
    b = _ctx("b", {0: _FIRE_PRIMARY}, initiative=999)
    resolved = resolve_register((a, b), 0, cards)
    assert [r.seat for r in resolved] == ["b", "a"]  # b's higher initiative wins the tie
    assert resolved[0].priority == resolved[1].priority == 600


@pytest.mark.unit
def test_seat_id_is_the_final_deterministic_tiebreak(cards: CardRegistry) -> None:
    # Equal priority AND equal initiative -> seat id ascending (total determinism).
    a = _ctx("a", {0: _FIRE_PRIMARY}, initiative=100)
    b = _ctx("b", {0: _FIRE_PRIMARY}, initiative=100)
    resolved = resolve_register((b, a), 0, cards)  # input order reversed on purpose
    assert [r.seat for r in resolved] == ["a", "b"]


@pytest.mark.unit
def test_every_seat_appears_in_each_register(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _ADVANCE}, register_count=2)
    b = _ctx("b", {0: _VENT, 1: _FIRE_SECONDARY}, register_count=2)
    round_rows = resolve_round((a, b), 2, cards)
    by_index: dict[int, set[str]] = {}
    for row in round_rows:
        by_index.setdefault(row.register_index, set()).add(row.seat)
    assert by_index == {0: {"a", "b"}, 1: {"a", "b"}}


# ---------------------------------------------------------------------------
# Empty-register rule (auto-REMAIN) vs heat-lock repeat-last — DISTINCTNESS
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_short_deck_auto_remains_out_of_range_registers(cards: CardRegistry) -> None:
    # register_count=4 but round_length=5: register index 4 auto-fills REMAIN.
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT, 3: _REPOSITION}, register_count=4)
    round_rows = resolve_round((a,), 5, cards)
    reg4 = [r for r in round_rows if r.register_index == 4]
    assert len(reg4) == 1
    row = reg4[0]
    assert row.outcome is SORegisterOutcome.AUTO_REMAIN
    assert row.card_id is None  # REMAIN is not a card
    assert row.action == "remain"
    assert row.fill_reason is SORegisterFillReason.SHORT_DECK
    assert row.priority == 0


@pytest.mark.unit
def test_heat_locked_register_repeats_last_program(cards: CardRegistry) -> None:
    # lock_depth=1 locks the last register (index 4); it repeats last round's card.
    a = _ctx(
        "a",
        {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT, 3: _REPOSITION},  # free registers 0..3
        register_count=5,
        lock_depth=1,
        previous={4: _FIRE_SECONDARY},  # what register 4 held last round
    )
    round_rows = resolve_round((a,), 5, cards)
    reg4 = next(r for r in round_rows if r.register_index == 4)
    assert reg4.outcome is SORegisterOutcome.HEAT_LOCKED
    assert reg4.card_id == _FIRE_SECONDARY  # repeat-last, a real card
    assert reg4.action == "fire_weapon"
    assert reg4.fill_reason is None  # NOT a short-deck fill
    assert reg4.priority == 550


@pytest.mark.unit
def test_auto_remain_and_heat_lock_are_observably_distinct(cards: CardRegistry) -> None:
    """The core design invariant: a short-deck empty register and a heat-locked
    repeat must be DIFFERENT ledger facts, never conflated."""
    short = _ctx("s", {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT, 3: _REPOSITION}, register_count=4)
    locked = _ctx(
        "l",
        {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT, 3: _REPOSITION},
        register_count=5,
        lock_depth=1,
        previous={4: _FIRE_SECONDARY},
    )
    short_reg4 = next(r for r in resolve_round((short,), 5, cards) if r.register_index == 4)
    locked_reg4 = next(r for r in resolve_round((locked,), 5, cards) if r.register_index == 4)

    # Distinct outcome enum.
    assert short_reg4.outcome is not locked_reg4.outcome
    # Distinct card presence: auto-REMAIN carries no card; heat-lock repeats one.
    assert short_reg4.card_id is None and locked_reg4.card_id is not None
    # Distinct fill reason: only the short-deck fill carries SHORT_DECK.
    assert short_reg4.fill_reason is SORegisterFillReason.SHORT_DECK
    assert locked_reg4.fill_reason is None


@pytest.mark.unit
def test_heat_lock_with_no_prior_program_is_still_distinct_from_auto_remain(
    cards: CardRegistry,
) -> None:
    # First round with a lock, nothing to repeat: HEAT_LOCKED w/ no card — but
    # STILL distinct from AUTO_REMAIN by its outcome enum.
    a = _ctx(
        "a",
        {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT, 3: _REPOSITION},
        register_count=5,
        lock_depth=1,
        previous=None,
    )
    reg4 = next(r for r in resolve_round((a,), 5, cards) if r.register_index == 4)
    assert reg4.outcome is SORegisterOutcome.HEAT_LOCKED
    assert reg4.card_id is None
    assert reg4.fill_reason is None  # not a short-deck fill


@pytest.mark.unit
def test_heat_lock_floor_keeps_register_zero_free_under_extreme_heat(cards: CardRegistry) -> None:
    # lock_depth beyond register_count: register 0 must stay the seat's free play.
    a = _ctx(
        "a",
        {0: _FIRE_PRIMARY},  # only register 0 is free
        register_count=5,
        lock_depth=99,
        previous={1: _ADVANCE, 2: _VENT, 3: _REPOSITION, 4: _FIRE_SECONDARY},
    )
    round_rows = resolve_round((a,), 5, cards)
    reg0 = next(r for r in round_rows if r.register_index == 0)
    assert reg0.outcome is SORegisterOutcome.RESOLVED  # free — the pilot's own play
    assert reg0.card_id == _FIRE_PRIMARY
    # Every other register is heat-locked (repeat-last), never zero agency.
    for idx in (1, 2, 3, 4):
        row = next(r for r in round_rows if r.register_index == idx)
        assert row.outcome is SORegisterOutcome.HEAT_LOCKED


# ---------------------------------------------------------------------------
# register_count is CONTRACT DATA, never hardcoded
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_register_count_comes_from_the_deck_contract(cards: CardRegistry) -> None:
    """The reducer uses the deck contract's register_count, not a literal 5."""
    deck = DeckRegistry.load().default()
    assert deck.register_count == 5  # the shipped default
    a = _ctx(
        "a",
        {i: _FIRE_PRIMARY for i in range(deck.register_count)},
        register_count=deck.register_count,
    )
    round_rows = resolve_round((a,), deck.register_count, cards)
    # Every register within register_count is a real play (no auto-REMAIN).
    assert all(r.outcome is SORegisterOutcome.RESOLVED for r in round_rows)


@pytest.mark.unit
def test_shorter_contract_register_count_changes_resolution(cards: CardRegistry) -> None:
    """Dropping register_count to 3 (a YAML-only asymmetry) auto-REMAINs 3 & 4 —
    proving the count is read, not baked to 5."""
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT}, register_count=3)
    round_rows = resolve_round((a,), 5, cards)
    auto = {r.register_index for r in round_rows if r.outcome is SORegisterOutcome.AUTO_REMAIN}
    assert auto == {3, 4}


# ---------------------------------------------------------------------------
# Malformed plans fail loudly
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_plan_missing_a_free_register_raises(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _ADVANCE}, register_count=5)  # 2,3,4 unprogrammed
    with pytest.raises(RegisterPlanError, match="must program exactly its free registers"):
        resolve_round((a,), 5, cards)


@pytest.mark.unit
def test_plan_programming_a_locked_register_raises(cards: CardRegistry) -> None:
    # Register 4 is locked, so the plan must NOT program it.
    ctx = ModelSOSeatResolutionContext(
        seat="a",
        register_count=5,
        initiative=100,
        lock_depth=1,
        plan=_plan(
            "a", {0: _FIRE_PRIMARY, 1: _ADVANCE, 2: _VENT, 3: _REPOSITION, 4: _FIRE_SECONDARY}
        ),
        previous_plan=None,
    )
    with pytest.raises(RegisterPlanError, match="must program exactly its free registers"):
        resolve_round((ctx,), 5, cards)


@pytest.mark.unit
def test_plan_with_duplicate_register_index_raises(cards: CardRegistry) -> None:
    payload = ModelSOPlanCommittedPayload(
        seat="a",
        registers=(
            ModelSOPlanRegister(register_index=0, card_id=_FIRE_PRIMARY),
            ModelSOPlanRegister(register_index=0, card_id=_ADVANCE),
        ),
        rationale=None,
        confidence=0.5,
    )
    ctx = ModelSOSeatResolutionContext(
        seat="a", register_count=2, initiative=1, plan=payload, previous_plan=None
    )
    with pytest.raises(RegisterPlanError, match="more than once"):
        resolve_round((ctx,), 2, cards)


# ---------------------------------------------------------------------------
# Replay validity — byte-identical + loud drift
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolution_is_deterministic_byte_identical(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _VENT}, initiative=50, register_count=2)
    b = _ctx("b", {0: _FIRE_PRIMARY, 1: _ADVANCE}, initiative=70, register_count=2)
    first = resolve_round((a, b), 2, cards)
    second = resolve_round((a, b), 2, cards)
    assert first == second  # pure function -> identical objects
    # And the serialized ledger form is byte-identical too.
    assert [r.model_dump(mode="json") for r in first] == [r.model_dump(mode="json") for r in second]


@pytest.mark.unit
def test_verify_replay_passes_on_matching_reconstruction(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _VENT}, initiative=50, register_count=2)
    b = _ctx("b", {0: _ADVANCE, 1: _FIRE_SECONDARY}, initiative=70, register_count=2)
    recorded = resolve_round((a, b), 2, cards)
    # Re-running the recorded plans reproduces the ledger exactly — no raise.
    verify_register_replay(recorded, (a, b), 2, cards)


@pytest.mark.unit
def test_verify_replay_raises_loudly_on_drift(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _FIRE_PRIMARY, 1: _VENT}, initiative=50, register_count=2)
    recorded = resolve_round((a,), 2, cards)
    # Simulate contract/algorithm drift: a recorded row whose priority no longer
    # matches what re-resolution produces.
    tampered = (
        recorded[0].model_copy(update={"priority": recorded[0].priority + 1}),
        *recorded[1:],
    )
    with pytest.raises(RegisterReplayDriftError, match="register-plan replay drift"):
        verify_register_replay(tampered, (a,), 2, cards)


@pytest.mark.unit
def test_round_length_below_one_raises(cards: CardRegistry) -> None:
    a = _ctx("a", {0: _FIRE_PRIMARY})
    with pytest.raises(ValueError, match="round_length must be >= 1"):
        resolve_round((a,), 0, cards)
