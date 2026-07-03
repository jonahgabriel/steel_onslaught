"""Replay round-trip for a card-dealing match — card system Phase 1.

The replay-validity invariant (``reconstruct_at_tick(final) == live_state``) is
non-negotiable and must hold for a card match: HAND_DEALT snapshots in the
ledger fold the hands back to byte-identical state, so a card match reconstructs
exactly like any other match.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout
from steel_onslaught.match.state import ModelSOMatchState
from steel_onslaught.reducers.scoring import verify_replay_validity
from steel_onslaught.replay.engine import ReplayEngine

LOADOUT_A = Path("contracts_data/loadouts/example_aggressive_light.yaml")
LOADOUT_B = Path("contracts_data/loadouts/example_predictive_heavy.yaml")

MATCH_ID = "match.test.replay-cards"
SEED = 4242
MAX_TICKS = 12


def _run_and_record(tmp_path: Path) -> tuple[ModelSOMatchState, SQLiteLedger]:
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
        cards_enabled=True,
    )
    live_state = runner.run()
    return live_state, ledger


@pytest.mark.integration
def test_card_match_replays_to_identical_state(tmp_path: Path) -> None:
    live_state, ledger = _run_and_record(tmp_path)
    replay = ReplayEngine(ledger, match_id=MATCH_ID)
    reconstructed = replay.reconstruct_at_tick(live_state.tick)
    assert reconstructed == live_state
    # The hands are a real part of the reconstructed state (not vacuously empty).
    assert reconstructed.hands
    assert reconstructed.hands == live_state.hands


@pytest.mark.integration
def test_card_match_passes_replay_validity_gate(tmp_path: Path) -> None:
    live_state, ledger = _run_and_record(tmp_path)
    assert verify_replay_validity(ledger, MATCH_ID, live_state) is True


@pytest.mark.integration
def test_hands_are_reconstructed_at_intermediate_ticks(tmp_path: Path) -> None:
    _live_state, ledger = _run_and_record(tmp_path)
    replay = ReplayEngine(ledger, match_id=MATCH_ID)
    # After the spawn deal (tick 0) both seats already hold a full hand, and the
    # replay fold reconstructs it from the ledger's HAND_DEALT snapshots.
    at_zero = replay.reconstruct_at_tick(0)
    assert set(at_zero.hands) == {"mech.a.01", "mech.b.01"}
    for hand in at_zero.hands.values():
        assert len(hand) == 5
