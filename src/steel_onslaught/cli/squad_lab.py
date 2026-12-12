"""Operate the restartable squad transfer experiment."""

from __future__ import annotations

from pathlib import Path

import click

from steel_onslaught.cli.squad_lab_corpus import corpus_command


@click.group("squad-lab")
def squad_lab_command() -> None:
    """Run squad experiments and curate replay-verified practice games."""


squad_lab_command.add_command(corpus_command)


@squad_lab_command.command("run")
@click.argument("inputs", nargs=-1, required=True)
@click.option("--output-dir", required=True, type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--jobs",
    type=click.IntRange(1, 16),
    default=1,
    show_default=True,
    help="Maximum simultaneous matches.",
)
@click.option(
    "--model-jobs",
    type=click.IntRange(1, 16),
    default=1,
    show_default=True,
    help="Maximum simultaneous matches with model seats.",
)
@click.option("--codex-home", envvar="CODEX_HOME", type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--endpoint",
    multiple=True,
    metavar="NAME=URL",
    help="Bind a manifest's named local endpoint for this invocation.",
)
def run_command(
    inputs: tuple[str, ...],
    output_dir: Path,
    jobs: int,
    model_jobs: int,
    codex_home: Path | None,
    endpoint: tuple[str, ...],
) -> None:
    """Run YAML manifests, directories of manifests, or quoted glob patterns."""
    from steel_onslaught.v2.transfer_runner import run_lab

    endpoints = {}
    for item in endpoint:
        name, separator, value = item.partition("=")
        if not separator or not name or not value or name in endpoints:
            raise click.ClickException("Each endpoint must bind one distinct NAME=URL.")
        endpoints[name] = value

    def read_endpoint(name: str) -> str | None:
        return click.Option(["--endpoint"], envvar=name).resolve_envvar_value(
            click.get_current_context()
        )

    try:
        result = run_lab(
            inputs,
            output_dir,
            jobs=jobs,
            model_jobs=model_jobs,
            codex_home=codex_home,
            endpoint_values=endpoints,
            endpoint_lookup=read_endpoint,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    completed = sum(row["status"] == "complete" for row in result["cases"])
    click.echo(
        f"{completed}/{len(result['cases'])} matches completed. "
        f"Report saved to {output_dir / 'report.json'}."
    )
    if not result["complete"]:
        raise click.ClickException(
            "See the failures directory. Rerun this batch to retry its failed cases."
        )
