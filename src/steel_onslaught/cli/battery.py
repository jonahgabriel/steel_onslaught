"""`so battery <experiment-ref>` — the resumable battery runner CLI (design §3).

"Continuously" means a resumable battery, not a daemon: every invocation
computes the outstanding cell set FROM THE SHARED LEDGER and runs only what
remains — an invocation interrupted and re-run five times over three days is
exactly as statistically valid as one ``--loop`` run left running. ``--loop``
is the identical outstanding-cell computation in a sleep/repeat wrapper,
nothing more.

This is the CLI *effect boundary*: the wall clock is read exactly once here
(mirroring ``cli/experiment.py``), and all file I/O lives here or in the
runner's ledger effect. The stats projection is pure compute over the ledger.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import click

from steel_onslaught.battery.registration import ExperimentAmendedError
from steel_onslaught.battery.runner import run_battery_pass
from steel_onslaught.contracts.experiment import (
    DEFAULT_EXPERIMENTS_DIR,
    ModelSOBatteryExperiment,
    load_experiment,
)
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.projections.battery.report import (
    compute_battery_report,
    render_markdown,
    write_battery_report,
)

_DIR_PATH = click.Path(file_okay=False, path_type=Path)


def _resolve_experiment_ref(ref: str) -> ModelSOBatteryExperiment:
    """A ref is a YAML path or a bare id under ``contracts_data/experiments/``."""
    path = Path(ref)
    if not path.is_file():
        named = DEFAULT_EXPERIMENTS_DIR / f"{ref}.yaml"
        if not named.is_file():
            raise click.ClickException(
                f"experiment ref {ref!r} is neither an existing YAML file nor a "
                f"registered experiment at {named}"
            )
        path = named
    try:
        return load_experiment(path)
    except ValueError as exc:
        raise click.ClickException(f"invalid experiment contract {path}: {exc}") from exc


@click.command(name="battery")
@click.argument("experiment_ref")
@click.option(
    "--ledger-path",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="ONE shared SQLite ledger for the whole battery (created if missing); "
    "completion is tracked from it — no separate state file.",
)
@click.option(
    "--output-dir",
    type=_DIR_PATH,
    required=True,
    help="Report artifacts: report.md, summary.yaml, summary.json.",
)
@click.option(
    "--loop",
    is_flag=True,
    default=False,
    help="Repeat the outstanding-cell computation until nothing runnable remains, "
    "sleeping between passes (for unattended runs).",
)
@click.option(
    "--sleep-seconds",
    type=click.FloatRange(min=0),
    default=5.0,
    show_default=True,
    help="Sleep between --loop passes.",
)
@click.option(
    "--report-only",
    is_flag=True,
    default=False,
    help="Skip execution; project the report from whatever the ledger holds.",
)
@click.option(
    "--max-cells",
    type=click.IntRange(min=1),
    default=None,
    help="Run at most this many cells this invocation (resume later).",
)
def battery_command(
    experiment_ref: str,
    ledger_path: Path,
    output_dir: Path,
    loop: bool,
    sleep_seconds: float,
    report_only: bool,
    max_cells: int | None,
) -> None:
    """Work down a pre-registered experiment battery, resumably.

    Cell identity is deterministic (match.{experiment}.{arm}.{seed}.{side});
    completion gates on MATCH_SCORED in the shared ledger, so interruption at
    any point loses at most the one in-flight cell, which the next invocation
    re-includes. Amending an experiment with recorded matches is refused —
    register a new id/revision instead.
    """
    experiment = _resolve_experiment_ref(experiment_ref)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)

    if not report_only:
        progress = _progress_echo
        try:
            while True:
                summary = run_battery_pass(
                    experiment,
                    ledger_path=ledger_path,
                    max_cells=max_cells,
                    echo=progress,
                )
                click.echo(
                    f"pass complete: ran {summary.cells_run} cells "
                    f"({summary.cells_completed}/{summary.cells_total} scored, "
                    f"{summary.runnable_outstanding} runnable outstanding)",
                    err=True,
                )
                if not loop or summary.runnable_outstanding == 0:
                    break
                time.sleep(sleep_seconds)
        except ExperimentAmendedError as exc:
            raise click.ClickException(str(exc)) from exc
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

    generated_at = datetime.now(UTC)  # the single wall-clock read
    ledger = SQLiteLedger(ledger_path)
    report = compute_battery_report(experiment, ledger, generated_at=generated_at)
    paths = write_battery_report(report, output_dir)
    click.echo(render_markdown(report))
    for kind in ("markdown", "yaml", "json"):
        click.echo(f"{kind}: {paths[kind]}")


def _progress_echo(line: str) -> None:
    # Progress is bookkeeping, not truth: stderr, like `so run`'s match_id.
    click.echo(line, err=True)


__all__ = ["battery_command"]
