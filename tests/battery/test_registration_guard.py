"""Pre-registration amendment guard (§2): completed cells freeze the contract."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from steel_onslaught.battery.cells import battery_universe
from steel_onslaught.battery.registration import (
    ExperimentAmendedError,
    register_or_verify_experiment,
)
from steel_onslaught.contracts.experiment import experiment_content_hash
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from tests.battery.conftest import append_match_scored, append_match_started, make_experiment

pytestmark = pytest.mark.unit


def test_first_invocation_registers(ledger_path: Path) -> None:
    exp = make_experiment()
    content_hash = register_or_verify_experiment(ledger_path, exp)
    assert content_hash == experiment_content_hash(exp)
    conn = sqlite3.connect(ledger_path)
    try:
        row = conn.execute(
            "SELECT content_hash FROM experiment_registrations WHERE experiment_id = ?",
            (exp.experiment_id,),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None and row[0] == content_hash


def test_same_contract_verifies_repeatedly(ledger_path: Path) -> None:
    exp = make_experiment()
    first = register_or_verify_experiment(ledger_path, exp)
    second = register_or_verify_experiment(ledger_path, exp)
    assert first == second


def test_amendment_with_completed_cells_is_refused(ledger_path: Path) -> None:
    exp = make_experiment(seed_battery=[1, 2])
    register_or_verify_experiment(ledger_path, exp)
    ledger = SQLiteLedger(ledger_path)
    append_match_scored(ledger, battery_universe(exp)[0], subject_won=None)

    amended = make_experiment(seed_battery=[1, 2, 3])  # "quietly adding seeds"
    with pytest.raises(ExperimentAmendedError, match="NEW experiment id"):
        register_or_verify_experiment(ledger_path, amended)


def test_amendment_with_any_recorded_match_is_refused(ledger_path: Path) -> None:
    # "An experiment contract with any recorded match against it is a fact of
    # the past" — even an unscored (interrupted) one freezes it.
    exp = make_experiment(seed_battery=[1, 2])
    register_or_verify_experiment(ledger_path, exp)
    ledger = SQLiteLedger(ledger_path)
    append_match_started(ledger, battery_universe(exp)[0])

    amended = make_experiment(seed_battery=[9, 10])
    with pytest.raises(ExperimentAmendedError):
        register_or_verify_experiment(ledger_path, amended)


def test_amendment_before_any_match_reregisters(ledger_path: Path) -> None:
    # A registered contract with ZERO recorded matches is still a draft.
    exp = make_experiment(seed_battery=[1, 2])
    register_or_verify_experiment(ledger_path, exp)
    amended = make_experiment(seed_battery=[1, 2, 3])
    new_hash = register_or_verify_experiment(ledger_path, amended)
    assert new_hash == experiment_content_hash(amended)


def test_new_experiment_id_is_the_sanctioned_path(ledger_path: Path) -> None:
    exp = make_experiment()
    register_or_verify_experiment(ledger_path, exp)
    ledger = SQLiteLedger(ledger_path)
    append_match_scored(ledger, battery_universe(exp)[0], subject_won=None)

    revised = make_experiment(experiment_id="test_battery_v2", seed_battery=[1, 2, 3])
    assert register_or_verify_experiment(ledger_path, revised) == experiment_content_hash(revised)
