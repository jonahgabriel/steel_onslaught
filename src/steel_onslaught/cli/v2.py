"""Launch the local Switchyard Relay operator console."""

import webbrowser
from functools import partial
from pathlib import Path

import click


@click.command("v2")
@click.option(
    "--port",
    type=click.IntRange(0, 65535),
    default=8768,
    show_default=True,
    help="Local HTTP port. Use 0 to select a free port.",
)
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=lambda: Path.home() / ".steel-onslaught" / "v2",
    help="Directory for saved matches.",
)
@click.option(
    "--codex-home",
    type=click.Path(file_okay=False, path_type=Path, resolve_path=True),
    envvar="CODEX_HOME",
    help="Use a specific Codex profile directory for the Luna pilots.",
)
@click.option("--browser/--no-browser", default=True, help="Open the local game in a browser.")
def v2_command(port: int, data_dir: Path, codex_home: Path | None, browser: bool) -> None:
    """Play Switchyard Relay, watch Luna pilots, or replay a saved match."""
    from steel_onslaught.v2.pilots import luna_order
    from steel_onslaught.v2.server import GameAlreadyRunningError, make_server, running_game_port

    try:
        server = make_server(data_dir, port, luna_pilot=partial(luna_order, codex_home=codex_home))
    except GameAlreadyRunningError as exc:
        active_port = running_game_port(data_dir)
        if active_port is None:
            raise click.ClickException(
                "The game owns this save directory but is not responding."
            ) from exc
        _show_game(active_port, browser)
        return
    except OSError as exc:
        raise click.ClickException(f"Could not launch the local game: {exc}") from exc
    try:
        _show_game(server.server_port, browser)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _show_game(port: int, browser: bool) -> None:
    url = f"http://127.0.0.1:{port}/"
    click.echo(f"Steel Onslaught V2  {url}", color=False)
    if browser:
        webbrowser.open(url)
