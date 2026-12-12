"""CLI adapter for the Freight Exchange headless comparison."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

import click


def save_report(output: Path, report: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=output.parent, delete=False
    ) as handle:
        scratch = Path(handle.name)
        try:
            json.dump(report, handle, indent=2)
            handle.write("\n")
        except BaseException:
            scratch.unlink(missing_ok=True)
            raise
    try:
        os.replace(scratch, output)
    finally:
        scratch.unlink(missing_ok=True)


@click.command("squad-experiment")
@click.option(
    "--pilot", type=click.Choice(["scripted", "luna"]), default="scripted", show_default=True
)
@click.option(
    "--seat", type=click.Choice(["both", "red", "blue"]), default="both", show_default=True
)
@click.option(
    "--condition",
    type=click.Choice(["all", "baseline", "loadout", "planning", "both"]),
    default="all",
    show_default=True,
)
@click.option(
    "--grid-size",
    type=click.IntRange(20, 64),
    default=20,
    show_default=True,
    help="Held-out grid side length. Practice history stays on the original 20x20 board.",
)
@click.option(
    "--allow-cross-grid-loadouts",
    is_flag=True,
    help="Use a frozen loadout chosen on a different grid. Requires --reuse-loadouts.",
)
@click.option(
    "--selection-only",
    is_flag=True,
    help="Record paired weapon selections without playing held-out matches.",
)
@click.option(
    "--reuse-loadouts",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Use the frozen selections from a prior report for the same study and pilot.",
)
@click.option(
    "--codex-home",
    envvar="CODEX_HOME",
    type=click.Path(file_okay=False, path_type=Path),
    help="Codex profile for live Luna.",
)
@click.option(
    "--output",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="New JSON report. Completed decisions and matches are checkpointed.",
)
def squad_experiment_command(
    pilot: Literal["scripted", "luna"],
    seat: Literal["both", "red", "blue"],
    condition: str,
    grid_size: int,
    allow_cross_grid_loadouts: bool,
    selection_only: bool,
    reuse_loadouts: Path | None,
    codex_home: Path | None,
    output: Path,
) -> None:
    """Compare past-match access during weapon selection and squad planning."""
    from steel_onslaught.v2.squad_experiment import CONDITIONS, HISTORY_GRID_SIZE, run_experiment

    requested_seats: tuple[Literal["red", "blue"], ...] = (
        ("red", "blue") if seat == "both" else (seat,)
    )
    requested_conditions = CONDITIONS if condition == "all" else (condition,)
    current: dict[str, Any] = {
        "status": "starting",
        "pilot": pilot,
        "gridSize": grid_size,
        "historyGridSize": HISTORY_GRID_SIZE,
        "requestedSeats": list(requested_seats),
        "requestedConditions": list(requested_conditions),
    }

    def record(report: dict[str, Any]) -> None:
        nonlocal current
        current = report
        save_report(output, report)

    try:
        frozen = json.loads(reuse_loadouts.read_text(encoding="utf-8")) if reuse_loadouts else None
        if reuse_loadouts and not isinstance(frozen, dict):
            raise ValueError("Expected a frozen JSON report.")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            json.dump(current, handle)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        result = run_experiment(
            pilot=pilot,
            grid_size=grid_size,
            allow_cross_grid_loadouts=allow_cross_grid_loadouts,
            seats=requested_seats,
            conditions=requested_conditions,
            selection_only=selection_only,
            reuse_loadouts=frozen,
            codex_home=codex_home,
            checkpoint=record,
        )
        save_report(output, result)
    except (OSError, ValueError, RuntimeError) as exc:
        save_report(output, {**current, "status": "failed", "error": str(exc)})
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{len(result['trials'])} completed held-out trials. Report saved to {output}.")


if __name__ == "__main__":
    squad_experiment_command()
