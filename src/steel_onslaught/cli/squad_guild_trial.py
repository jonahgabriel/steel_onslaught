"""Launch one squad match using per-team guild overlay snapshots."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import click

if TYPE_CHECKING:
    from steel_onslaught.v2.squad_rules import GuildOverlay


def _read_overlay(path: Path) -> GuildOverlay:
    import yaml  # type: ignore[import-untyped]
    from pydantic import ValidationError

    from steel_onslaught.v2.squad_rules import GuildOverlay

    text = path.read_text(encoding="utf-8")
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        if not isinstance(node, yaml.MappingNode) or any(
            not isinstance(key, yaml.ScalarNode)
            or key.tag != "tag:yaml.org,2002:str"
            or not isinstance(value, yaml.ScalarNode)
            for key, value in node.value
        ):
            raise ValueError(f"{path.name} must contain one flat guild mapping.")
        keys = [key.value for key, _ in node.value]
        if len(set(keys)) != len(keys):
            raise ValueError(f"{path.name} contains duplicate guild fields.")
        return GuildOverlay.model_validate(yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path.name} is not a valid guild YAML document.") from exc
    except ValidationError as exc:
        raise ValueError(
            f"{path.name} requires version squad-guild.v1, guild courier or foundry, "
            "and an integer tier from -2 to 2."
        ) from exc


_OVERLAY_PATH = click.Path(exists=True, dir_okay=False, path_type=Path)


@click.command("squad-guild-trial")
@click.option("--red-overlay", type=_OVERLAY_PATH, help="Red guild YAML. Omit for neutral.")
@click.option("--blue-overlay", type=_OVERLAY_PATH, help="Blue guild YAML. Omit for neutral.")
@click.option("--grid-size", type=click.IntRange(20, 64), default=20, show_default=True)
@click.option("--mirrored", is_flag=True, help="Rotate the starting positions and relays.")
@click.option(
    "--pilot",
    type=click.Choice(["scripted", "luna"]),
    default="scripted",
    show_default=True,
    help="Pilot for both teams. Luna uses the signed-in Codex CLI.",
)
@click.option(
    "--codex-home",
    type=click.Path(file_okay=False, path_type=Path),
    envvar="CODEX_HOME",
    help="Optional Codex profile directory for Luna.",
)
@click.option(
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="A new JSON replay file.",
)
def squad_guild_trial_command(
    red_overlay: Path | None,
    blue_overlay: Path | None,
    grid_size: int,
    mirrored: bool,
    pilot: Literal["scripted", "luna"],
    codex_home: Path | None,
    output: Path,
) -> None:
    """Play a complete guild trial with a brawler and sniper on each team."""
    from steel_onslaught.cli.squad_experiment import save_report
    from steel_onslaught.v2.squad_experiment import guild_snapshot, run_guild_trial

    try:
        paths = [p.resolve() if p is not None else None for p in (red_overlay, blue_overlay)]
        selected = {p: _read_overlay(p) for p in dict.fromkeys(paths) if p is not None}
        red, blue = (selected[p] if p is not None else None for p in paths)
        started = {
            "version": "squad-guild-trial.v1",
            "status": "starting",
            "pilot": pilot,
            "gridSize": grid_size,
            "mirrored": mirrored,
            "guilds": guild_snapshot(red, blue),
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            json.dump(started, handle)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        result = run_guild_trial(
            pilot=pilot,
            grid_size=grid_size,
            mirrored=mirrored,
            red_guild=red,
            blue_guild=blue,
            codex_home=codex_home,
        )
        save_report(output, result)
    except (OSError, ValueError, RuntimeError) as exc:
        save_report(output, {**started, "status": "failed", "error": str(exc)})
        raise click.ClickException(str(exc)) from exc
    click.echo(
        f"{result['winner']} ({result['reason']}) after {len(result['rounds'])} rounds. "
        f"Replay saved to {output}."
    )
