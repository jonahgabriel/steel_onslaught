"""Export verified public source games for the transfer lab."""

from __future__ import annotations

import json
from pathlib import Path

import click

from steel_onslaught.v2.transfer_context import SeatChoice, export_transcript, make_corpus


@click.command("corpus")
@click.option(
    "--source",
    multiple=True,
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Completed source report. Repeat to preserve source order.",
)
@click.option("--seat", required=True, type=click.Choice(["red", "blue", "receiver"]))
@click.option(
    "--group-id", required=True, help="Practice group ID, used to prevent evaluation leakage."
)
@click.option("--trial-id", help="Trial ID within a multi-trial report.")
@click.option(
    "--output",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="New corpus JSON file.",
)
def corpus_command(
    source: tuple[Path, ...], seat: SeatChoice, group_id: str, trial_id: str | None, output: Path
) -> None:
    """Verify each finished game and export its pilot's public experience."""
    try:
        entries = []
        for path in source:
            report = json.loads(path.read_bytes())
            if not isinstance(report, dict):
                raise ValueError("Source report must be a JSON object.")
            entries.append(
                export_transcript(report, source_seat=seat, group_id=group_id, trial_id=trial_id)
            )
        document = make_corpus(entries)
        serialized = (
            json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            handle.write(serialized)
    except (OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Wrote {len(entries)} verified source game(s) to {output}")
