"""`so battery` CLI — resumable runner + report at the effect boundary."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from click.testing import CliRunner

from steel_onslaught.cli.main import main
from tests.battery.conftest import make_experiment

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def _write_experiment(tmp_path: Path, **overrides: object) -> Path:
    exp = make_experiment(**overrides)
    path = tmp_path / f"{exp.experiment_id}.yaml"
    path.write_text(yaml.safe_dump(exp.model_dump(mode="json"), sort_keys=False), encoding="utf-8")
    return path


def test_battery_runs_and_writes_report(tmp_path: Path) -> None:
    exp_path = _write_experiment(tmp_path)
    ledger = tmp_path / "ledger.sqlite3"
    out = tmp_path / "out"
    result = CliRunner().invoke(
        main,
        [
            "battery",
            str(exp_path),
            "--ledger-path",
            str(ledger),
            "--output-dir",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "# Battery report: test_battery" in result.output
    assert "target_n_reached" in result.output
    for artifact in ("report.md", "summary.yaml", "summary.json"):
        assert (out / artifact).is_file()


def test_battery_reinvocation_is_idempotent(tmp_path: Path) -> None:
    exp_path = _write_experiment(tmp_path)
    ledger = tmp_path / "ledger.sqlite3"
    out = tmp_path / "out"
    args = ["battery", str(exp_path), "--ledger-path", str(ledger), "--output-dir", str(out)]
    first = CliRunner().invoke(main, args)
    assert first.exit_code == 0, first.output
    second = CliRunner().invoke(main, args)
    assert second.exit_code == 0, second.output
    assert "ran 0 cells" in second.output


def test_report_only_skips_execution(tmp_path: Path) -> None:
    exp_path = _write_experiment(tmp_path)
    ledger = tmp_path / "ledger.sqlite3"
    out = tmp_path / "out"
    result = CliRunner().invoke(
        main,
        [
            "battery",
            str(exp_path),
            "--ledger-path",
            str(ledger),
            "--output-dir",
            str(out),
            "--report-only",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "cells completed: 0 / 4" in result.output
    assert "operator_abort" in result.output  # nothing ran, honestly labeled


def test_amended_experiment_is_refused(tmp_path: Path) -> None:
    exp_path = _write_experiment(tmp_path)
    ledger = tmp_path / "ledger.sqlite3"
    out = tmp_path / "out"
    args = ["battery", str(exp_path), "--ledger-path", str(ledger), "--output-dir", str(out)]
    assert CliRunner().invoke(main, args).exit_code == 0

    amended = _write_experiment(tmp_path, seed_battery=[1, 2, 3])  # same id, new seeds
    result = CliRunner().invoke(
        main,
        [
            "battery",
            str(amended),
            "--ledger-path",
            str(ledger),
            "--output-dir",
            str(out),
        ],
    )
    assert result.exit_code != 0
    assert "NEW experiment id" in result.output


def test_unknown_experiment_ref_fails(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        [
            "battery",
            "definitely_not_registered",
            "--ledger-path",
            str(tmp_path / "l.sqlite3"),
            "--output-dir",
            str(tmp_path / "out"),
        ],
    )
    assert result.exit_code != 0
    assert "experiment ref" in result.output
