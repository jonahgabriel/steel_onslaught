"""Shared battery-test fixtures: tiny experiments + synthetic scored cells."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from steel_onslaught.battery.cells import ModelSOBatteryCell
from steel_onslaught.contracts.experiment import ModelSOBatteryExperiment
from steel_onslaught.events.envelope import (
    ModelSOEventSubject,
    SOEventType,
    make_event,
)
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger

# Guaranteed-draw pairing (Proof-of-Life precedent): both loadouts are
# structurally passive (no weapons, no sensors), so every cell runs to the
# max_ticks bound quickly and deterministically.
PASSIVE_A = "proof_red_defensive_passive"
PASSIVE_B = "proof_blue_defensive_passive"

# Decisive pairing used by the smoke experiment.
HUNTER = "proof_blue_aggressive_hunter"
IRONCLAD = "proof_red_predictive_ironclad"


def make_experiment(**overrides: object) -> ModelSOBatteryExperiment:
    """A tiny, fast experiment: 1 arm x 2 seeds x 2 sides, 5-tick draws."""
    data: dict[str, object] = {
        "experiment_id": "test_battery",
        "arms": [
            {
                "arm_id": "passive",
                "loadout_a_ref": PASSIVE_A,
                "loadout_b_ref": PASSIVE_B,
            }
        ],
        "seed_battery": [1, 2],
        "metrics": ["win_rate_ci"],
        "max_ticks": 5,
    }
    data.update(overrides)
    return ModelSOBatteryExperiment.model_validate(data)


def append_match_started(ledger: SQLiteLedger, cell: ModelSOBatteryCell) -> None:
    """Simulate an interrupted cell: MATCH_STARTED recorded, never scored.

    (The transactional runner itself never leaves this shape behind — it rolls
    back — but the outstanding-set computation must gate on MATCH_SCORED
    regardless of how the rows got there.)
    """
    ledger.append(
        make_event(
            match_id=cell.match_id,
            tick=0,
            sequence_in_tick=0,
            event_type=SOEventType.MATCH_STARTED,
            producer_node="node.test.synthetic",
            subject=ModelSOEventSubject(mech_id="*", player_id="*"),
            payload={"seed": cell.seed, "max_ticks": 5, "mechs": []},
            correlation_id=uuid4(),
        )
    )


def append_match_scored(
    ledger: SQLiteLedger,
    cell: ModelSOBatteryCell,
    *,
    subject_won: bool | None,
    tick: int = 5,
) -> None:
    """Synthesize a terminal MATCH_SCORED for *cell*.

    ``subject_won``: True = the arm's subject configuration won the cell,
    False = it lost, None = draw. Mirrors the scoring reducer's kind-tagged
    payload fields the projection consumes (winner_player_id / is_draw).
    """
    if subject_won is None:
        winner = "player.a"  # draws store a placeholder winner slot
        is_draw = True
    else:
        subject = cell.subject_player_id
        other = "player.b" if subject == "player.a" else "player.a"
        winner = subject if subject_won else other
        is_draw = False
    ledger.append(
        make_event(
            match_id=cell.match_id,
            tick=tick,
            sequence_in_tick=0,
            event_type=SOEventType.MATCH_SCORED,
            producer_node="node.test.synthetic",
            subject=ModelSOEventSubject(mech_id="*", player_id="*"),
            payload={
                "kind": "steel_onslaught.match_scored",
                "winner_player_id": winner,
                "is_draw": is_draw,
            },
            correlation_id=uuid4(),
        )
    )


@pytest.fixture
def ledger_path(tmp_path: Path) -> Path:
    return tmp_path / "battery-ledger.sqlite3"
