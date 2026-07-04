"""Runtime register-mode tests — card system Phase 2 (execution step 3).

These prove the register engine is actually WIRED into the match runner: a real
match enters plan phases, emits PLAN_COMMITTED (ordered registers + rationale),
resolves registers in priority order (REGISTER_RESOLVED), drives real combat from
the programmed cards, and honors contract register_count, the empty-register rule
(AUTO_REMAIN), and heat-lock (repeat-last) — the last two observably DISTINCT.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.cards.registry import CardRegistry, DeckRegistry
from steel_onslaught.contracts.deck import ModelSODeck, ModelSODeckEntry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.match.fold import MatchContractCatalog
from steel_onslaught.match.runner import MatchRunner, load_loadout
from steel_onslaught.match.state import SOMatchStatus

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

MATCH_ID = "match.test.registers"


def _run(
    *,
    seed: int = 4242,
    max_ticks: int = 22,
    round_length: int = 5,
    deck_registry: DeckRegistry | None = None,
    catalog: MatchContractCatalog | None = None,
) -> tuple[Any, list[ModelSOEventEnvelope], MatchRunner]:
    bus = InProcessEventBus()
    collected: list[ModelSOEventEnvelope] = []
    bus.subscribe(collected.append)
    runner = MatchRunner(
        match_id=MATCH_ID,
        seed=seed,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=max_ticks,
        registers_enabled=True,
        round_length=round_length,
        deck_registry=deck_registry,
        catalog=catalog,
    )
    final = runner.run()
    return final, collected, runner


def _by_type(events: list[ModelSOEventEnvelope], t: SOEventType) -> list[ModelSOEventEnvelope]:
    return [e for e in events if e.event_type is t]


def _short_deck_registry(register_count: int) -> DeckRegistry:
    """A deck whose register_count is contract data (used to prove it's not hardcoded)."""
    deck = ModelSODeck(
        id="deck.test.short",
        display_name="Short Register Deck",
        hand_size=5,
        register_count=register_count,
        cards=(
            ModelSODeckEntry(card_id="card.attack.fire_primary", count=5),
            ModelSODeckEntry(card_id="card.attack.fire_secondary", count=4),
            ModelSODeckEntry(card_id="card.movement.advance", count=6),
            ModelSODeckEntry(card_id="card.movement.reposition", count=3),
            ModelSODeckEntry(card_id="card.vent.emergency_vent", count=4),
        ),
    )
    return DeckRegistry({deck.id: deck}, default_deck_id=deck.id)


def _redline_catalog() -> MatchContractCatalog:
    """Catalog with every boiler forced to redline immediately (heat >= 1), high
    rupture so the mech stays alive — the deterministic way to exercise the
    runtime heat-lock path (natural play never sustains redline)."""
    catalog = MatchContractCatalog.load(None)
    for boiler_id, spec in list(catalog.boilers.items()):
        catalog.boilers[boiler_id] = spec.model_copy(
            update={"redline_threshold": 1, "rupture_threshold": 100000}
        )
    return catalog


# ---------------------------------------------------------------------------
# The engine is wired: plan phase runs end-to-end
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_register_match_terminates() -> None:
    final, _events, _runner = _run(max_ticks=12)
    assert final.status is SOMatchStatus.ENDED


@pytest.mark.integration
def test_plan_committed_emitted_per_round_per_seat() -> None:
    _final, events, _runner = _run(max_ticks=15, round_length=5)
    plans = _by_type(events, SOEventType.PLAN_COMMITTED)
    assert plans, "register mode must emit PLAN_COMMITTED — the plan phase must run"
    # Rounds open at ticks 0, 5, 10 -> 3 rounds x 2 seats.
    assert len(plans) == 6
    for e in plans:
        payload = e.payload
        assert payload["seat"] in {"a", "b"}
        # Ordered registers, one card each, indices ascending.
        indices = [r["register_index"] for r in payload["registers"]]
        assert indices == sorted(indices)
        assert all(r["card_id"] is not None for r in payload["registers"])
        assert "rationale" in payload  # rationale channel present (None for heuristics)


@pytest.mark.integration
def test_register_resolved_priority_ordered() -> None:
    _final, events, _runner = _run(max_ticks=12)
    resolved = _by_type(events, SOEventType.REGISTER_RESOLVED)
    assert resolved, "register mode must emit REGISTER_RESOLVED"
    # The bus is the sole authority for sequence_in_tick, but the runner EMITS
    # each register's rows in priority-rank order, so among the REGISTER_RESOLVED
    # rows of a tick the bus sequence is monotonic in priority_rank — the ledger
    # preserves the simultaneous-resolution priority order.
    by_tick: dict[int, list[ModelSOEventEnvelope]] = {}
    for e in resolved:
        by_tick.setdefault(e.tick, []).append(e)
    for tick_rows in by_tick.values():
        in_ledger_order = sorted(tick_rows, key=lambda e: e.sequence_in_tick)
        ranks = [e.payload["priority_rank"] for e in in_ledger_order]
        assert ranks == sorted(ranks) == list(range(len(ranks)))
        priorities = [e.payload["priority"] for e in in_ledger_order]
        assert priorities == sorted(priorities, reverse=True)


@pytest.mark.integration
def test_registers_drive_real_combat() -> None:
    """The programmed cards actually resolve into engine intents (not just events)."""
    _final, events, _runner = _run(max_ticks=22)
    # Movement and/or weapon fire must occur — cards translate to real intents.
    movement = _by_type(events, SOEventType.MOVEMENT_RESOLVED)
    fired = _by_type(events, SOEventType.WEAPON_FIRED)
    assert movement or fired, "programmed cards must drive real intent resolution"
    # Causation chain: a resolved combat event -> its intent -> the REGISTER_RESOLVED
    # that programmed it (WEAPON_FIRED/MOVEMENT_RESOLVED chain through the intent).
    resolved_ids = {e.envelope.message_id for e in _by_type(events, SOEventType.REGISTER_RESOLVED)}
    intents = [
        e
        for e in events
        if e.event_type in (SOEventType.WEAPON_FIRE_INTENT, SOEventType.MOVE_INTENT)
    ]
    assert intents, "programmed cards must emit intents"
    for intent in intents:
        assert intent.envelope.causation_id in resolved_ids  # intent <- REGISTER_RESOLVED
    intent_ids = {e.envelope.message_id for e in intents}
    for e in fired:
        assert e.envelope.causation_id in intent_ids  # WEAPON_FIRED <- WEAPON_FIRE_INTENT


@pytest.mark.integration
def test_register_count_comes_from_contract_not_hardcoded() -> None:
    # A deck with register_count=3 (< the round length of 5) resolves exactly 3
    # real registers per seat per round; the remaining 2 auto-REMAIN.
    _final, events, _runner = _run(
        max_ticks=6, round_length=5, deck_registry=_short_deck_registry(3)
    )
    resolved = _by_type(events, SOEventType.REGISTER_RESOLVED)
    # First round only (ticks 1..5), seat "a".
    first_round_a = [e for e in resolved if e.tick <= 5 and e.payload["seat"] == "a"]
    outcomes = [
        e.payload["outcome"]
        for e in sorted(first_round_a, key=lambda e: e.payload["register_index"])
    ]
    assert outcomes.count("resolved") == 3  # register_count from the deck contract
    assert outcomes.count("auto_remain") == 2  # 5 - 3 short-deck registers


@pytest.mark.integration
def test_auto_remain_is_short_deck_and_carries_no_card() -> None:
    _final, events, _runner = _run(max_ticks=14, round_length=6)  # register_count 5 < 6
    auto = [
        e
        for e in _by_type(events, SOEventType.REGISTER_RESOLVED)
        if e.payload["outcome"] == "auto_remain"
    ]
    assert auto, "round_length beyond register_count must auto-REMAIN the extra register"
    for e in auto:
        assert e.payload["card_id"] is None  # REMAIN is not a card
        assert e.payload["fill_reason"] == "short_deck"
        assert e.payload["register_index"] >= 5


# ---------------------------------------------------------------------------
# Heat-lock (repeat-last) at runtime — DISTINCT from AUTO_REMAIN
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_heat_lock_repeat_last_at_runtime() -> None:
    _final, events, runner = _run(max_ticks=30, catalog=_redline_catalog())
    heat_locked = [
        e
        for e in _by_type(events, SOEventType.REGISTER_RESOLVED)
        if e.payload["outcome"] == "heat_locked"
    ]
    assert heat_locked, "a sustained-redline match must lock registers (repeat-last)"
    # Heat-lock repeats a REAL previous card (once there is a prior round to repeat).
    repeated = [e for e in heat_locked if e.payload["card_id"] is not None]
    assert repeated, "heat-lock must repeat the previous round's card"
    for e in repeated:
        assert e.payload["fill_reason"] is None  # NOT a short-deck fill
    # Floor of one free register: some register still RESOLVED every round.
    assert any(c.lock_depth > 0 for r in runner.resolved_rounds for c in r.contexts)


@pytest.mark.integration
def test_heat_lock_and_auto_remain_are_distinguishable() -> None:
    # The two empty-register kinds are DIFFERENT ledger facts and must never be
    # confused: a short-deck AUTO_REMAIN (no card, fill_reason=short_deck) vs a
    # heat-lock repeat-last (HEAT_LOCKED, a real repeated card, no fill_reason).
    # Sourced from the two matches that reliably produce each.
    _f1, redline_events, _r1 = _run(max_ticks=30, catalog=_redline_catalog())
    _f2, shortdeck_events, _r2 = _run(max_ticks=14, round_length=6)
    heat_locked = [
        e
        for e in _by_type(redline_events, SOEventType.REGISTER_RESOLVED)
        if e.payload["outcome"] == "heat_locked" and e.payload["card_id"] is not None
    ]
    auto_remain = [
        e
        for e in _by_type(shortdeck_events, SOEventType.REGISTER_RESOLVED)
        if e.payload["outcome"] == "auto_remain"
    ]
    assert heat_locked, "redline match must produce heat-locked repeat-last rows"
    assert auto_remain, "short-deck match must produce auto-REMAIN rows"
    # Distinct signatures — no overlap on the fields that tell them apart.
    for e in heat_locked:
        assert e.payload["outcome"] == "heat_locked"
        assert e.payload["card_id"] is not None  # repeats a real card
        assert e.payload["fill_reason"] is None  # NOT a short-deck fill
    for e in auto_remain:
        assert e.payload["outcome"] == "auto_remain"
        assert e.payload["card_id"] is None  # REMAIN is not a card
        assert e.payload["fill_reason"] == "short_deck"


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_same_seed_identical_register_stream() -> None:
    _f1, one, _r1 = _run(seed=7, max_ticks=20)
    _f2, two, _r2 = _run(seed=7, max_ticks=20)

    def fingerprint(
        events: list[ModelSOEventEnvelope],
    ) -> list[tuple[int, int, str, dict[str, Any]]]:
        return [
            (e.tick, e.sequence_in_tick, e.event_type.value, e.payload)
            for e in events
            if e.event_type in (SOEventType.PLAN_COMMITTED, SOEventType.REGISTER_RESOLVED)
        ]

    assert fingerprint(one) == fingerprint(two)


@pytest.mark.integration
def test_registers_off_by_default_emits_no_register_events() -> None:
    bus = InProcessEventBus()
    collected: list[ModelSOEventEnvelope] = []
    bus.subscribe(collected.append)
    runner = MatchRunner(
        match_id=MATCH_ID,
        seed=1,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=8,
    )
    runner.run()
    assert not _by_type(collected, SOEventType.PLAN_COMMITTED)
    assert not _by_type(collected, SOEventType.REGISTER_RESOLVED)
    assert runner.resolved_rounds == []


# module-level import guard for the fixture cards (fail fast if the deck drifts)
assert CardRegistry.load().ids()
