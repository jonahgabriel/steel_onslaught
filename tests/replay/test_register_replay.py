"""Register-layer replay honesty on a REAL match — card system Phase 2.

The prong the pure-reducer unit tests cannot reach: run an actual register match
to a recorded ledger, then prove the programmed register plans reconstruct
byte-identical when re-run through the pure reducer, and that any drift under the
recorded match fails LOUDLY. Also proves the wire-level PLAN_COMMITTED /
REGISTER_RESOLVED land in the ledger end-to-end and match state still replays
byte-identical (register events are fold no-ops).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.cards.registers import (
    RegisterReplayDriftError,
    verify_register_replay_over_rounds,
)
from steel_onslaught.cards.registry import CardRegistry
from steel_onslaught.events.card_payloads import ModelSOPlanCommittedPayload
from steel_onslaught.events.envelope import SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout, run_match
from steel_onslaught.match.state import ModelSOMatchState, SOMatchStatus
from steel_onslaught.reducers.scoring import verify_replay_validity
from steel_onslaught.replay.engine import ReplayEngine

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

MATCH_ID = "match.test.register-replay"
SEED = 4242
MAX_TICKS = 22


def _run_and_record(tmp_path: Path) -> tuple[ModelSOMatchState, SQLiteLedger, MatchRunner]:
    ledger = SQLiteLedger(tmp_path / f"{MATCH_ID}.sqlite")
    bus = InProcessEventBus()
    bus.subscribe(ledger.append)
    runner = MatchRunner(
        match_id=MATCH_ID,
        seed=SEED,
        loadout_a=load_loadout(LOADOUT_A),
        loadout_b=load_loadout(LOADOUT_B),
        bus=bus,
        max_ticks=MAX_TICKS,
        registers_enabled=True,
        round_length=5,
    )
    live_state = runner.run()
    return live_state, ledger, runner


@pytest.mark.integration
def test_register_match_replays_to_identical_state(tmp_path: Path) -> None:
    live_state, ledger, _runner = _run_and_record(tmp_path)
    replay = ReplayEngine(ledger, match_id=MATCH_ID)
    reconstructed = replay.reconstruct_at_tick(live_state.tick)
    assert reconstructed == live_state
    assert verify_replay_validity(ledger, MATCH_ID, live_state) is True


@pytest.mark.integration
def test_register_plans_reconstruct_byte_identical(tmp_path: Path) -> None:
    """PRONG 3: a real match's register plans reconstruct byte-identical on replay."""
    _live_state, _ledger, runner = _run_and_record(tmp_path)
    assert runner.resolved_rounds, "a real register match must drive plan phases"
    # Re-run the pure reducer over the exact recorded contexts — must reproduce
    # the emitted REGISTER_RESOLVED sequence byte-for-byte (raises on drift).
    verify_register_replay_over_rounds(tuple(runner.resolved_rounds), CardRegistry.load())


@pytest.mark.integration
def test_register_replay_fails_loud_on_card_priority_drift(tmp_path: Path) -> None:
    """Replay honesty is real: edit a card's priority under the recorded match and
    re-verification raises LOUDLY (it never silently re-folds with new mechanics)."""
    _live_state, _ledger, runner = _run_and_record(tmp_path)
    # A drifted registry: bump one attack card's priority (changes resolution order).
    real = CardRegistry.load()
    drifted_card = real.require("card.attack.fire_primary").model_copy(update={"priority": 1})
    drifted = CardRegistry(
        {cid: real.require(cid) for cid in real.ids()} | {drifted_card.id: drifted_card}
    )
    with pytest.raises(RegisterReplayDriftError):
        verify_register_replay_over_rounds(tuple(runner.resolved_rounds), drifted)


@pytest.mark.integration
def test_plan_committed_present_in_ledger_and_matches_captured_plans(tmp_path: Path) -> None:
    """PRONG 5: wire-level PLAN_COMMITTED lands in the ledger with ordered registers,
    and the persisted plans are exactly the ones the reducer resolved."""
    _live_state, ledger, runner = _run_and_record(tmp_path)
    ledger_events = list(ledger.read_all(MATCH_ID))
    plan_events = [e for e in ledger_events if e.event_type is SOEventType.PLAN_COMMITTED]
    resolved_events = [e for e in ledger_events if e.event_type is SOEventType.REGISTER_RESOLVED]
    assert plan_events, "PLAN_COMMITTED must be persisted in the ledger end-to-end"
    assert resolved_events, "REGISTER_RESOLVED must be persisted in the ledger end-to-end"
    # The plans in the ledger are exactly the plans the reducer folded — from-ledger
    # reconstruction is byte-identical to the captured contexts (matched by seat +
    # the full ordered register program).
    ledger_plans = [ModelSOPlanCommittedPayload.model_validate(e.payload) for e in plan_events]
    ledger_by_seat_registers = {
        (p.seat, tuple((r.register_index, r.card_id) for r in p.registers)) for p in ledger_plans
    }
    for record in runner.resolved_rounds:
        for ctx in record.contexts:
            key = (ctx.seat, tuple((r.register_index, r.card_id) for r in ctx.plan.registers))
            assert key in ledger_by_seat_registers


@pytest.mark.integration
def test_run_match_entrypoint_applies_register_gate(tmp_path: Path) -> None:
    """End-to-end via the canonical run_match entrypoint: registers drive a real
    match, the register replay-honesty gate runs, and the ledger carries the wire
    events."""
    ledger_path = tmp_path / "e2e.sqlite"
    leaderboard_path = tmp_path / "leaderboard.json"
    final = run_match(
        red_loadout=LOADOUT_A,
        blue_loadout=LOADOUT_B,
        seed=SEED,
        max_ticks=MAX_TICKS,
        ledger_path=ledger_path,
        leaderboard_path=leaderboard_path,
        registers_enabled=True,
        round_length=5,
    )
    assert final.status is SOMatchStatus.ENDED
    events = list(SQLiteLedger(ledger_path).read_all_matches())
    assert any(e.event_type is SOEventType.PLAN_COMMITTED for e in events)
    assert any(e.event_type is SOEventType.REGISTER_RESOLVED for e in events)
