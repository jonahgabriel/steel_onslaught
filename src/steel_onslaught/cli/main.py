"""`so` command line — Task 28.

Commands:
  - ``so run``         drive a live match through the minimal runner stack
  - ``so replay``      re-emit ledger events through a fresh bus + renderer
  - ``so leaderboard`` query the leaderboard projection (materialised by
    the Task 30 handler into the same SQLite file as the event ledger)

All match output is rendered by ``CliTextRenderer`` on stdout; bookkeeping
(`match_id`) goes to stderr so that same-seed runs stay byte-identical on
stdout.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import click
import ulid

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.cli.adaptation import adaptation_command
from steel_onslaught.cli.balance import balance_command
from steel_onslaught.cli.experiment import learn_experiment_command
from steel_onslaught.cli.learn import learn_command
from steel_onslaught.cli.serve import serve_command
from steel_onslaught.contracts.arena import load_arena
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOAppliedOverlay,
    ModelSOPilotOverlay,
    ModelSOResolvedPilotRecord,
    load_overlay,
    overlay_content_hash,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import DEFAULT_PILOTS_DIR, PilotSpecRegistry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout, pilot_from_spec
from steel_onslaught.pilots.schemas import PilotProtocol
from steel_onslaught.projections.cli.renderer import CliTextRenderer
from steel_onslaught.projections.leaderboard.handler import LeaderboardHandler
from steel_onslaught.reducers.scoring import ReducerScoring, verify_replay_validity

_LOADOUT_PATH = click.Path(exists=True, dir_okay=False, path_type=Path)
_LEDGER_PATH_EXISTING = click.Path(exists=True, dir_okay=False, path_type=Path)

_LEADERBOARD_TOP_SQL = """
SELECT match_id, winner_player_id, winner_loadout_id, winner_score, duration_ticks
  FROM leaderboard_entries
 WHERE is_draw = 0
 ORDER BY winner_score DESC, match_id ASC
 LIMIT ?
"""


# Named overlay refs resolve under this directory (sibling of the pilot specs;
# the registry's non-recursive *.yaml glob never picks these up as specs).
_OVERLAYS_DIR = DEFAULT_PILOTS_DIR / "overlays"


def _resolve_overlay_ref(ref: str) -> tuple[str, ModelSOPilotOverlay]:
    """Resolve one ``--overlay`` ref to ``(overlay_id, overlay)``.

    A ref is either a YAML file path or a bare name looked up as
    ``contracts_data/pilots/overlays/<name>.yaml``. The overlay_id recorded in
    MATCH_STARTED provenance is the file's stem (the content hash is the
    load-bearing part; the id is the human-readable handle).
    """
    path = Path(ref)
    if not path.is_file():
        named = _OVERLAYS_DIR / f"{ref}.yaml"
        if not named.is_file():
            raise click.ClickException(
                f"overlay ref {ref!r} is neither an existing YAML file nor a named "
                f"overlay at {named}"
            )
        path = named
    return path.stem, load_overlay(path)


@click.group()
def main() -> None:
    """Steel Onslaught — steampunk tactical mech duels."""


main.add_command(serve_command)
main.add_command(balance_command)
main.add_command(learn_command)
main.add_command(learn_experiment_command)
main.add_command(adaptation_command)


@main.command(name="run")
@click.option("--loadout-a", "loadout_a_path", type=_LOADOUT_PATH, required=True)
@click.option("--loadout-b", "loadout_b_path", type=_LOADOUT_PATH, required=True)
@click.option("--seed", type=click.IntRange(min=0), required=True)
@click.option(
    "--ledger-path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Append every event to this SQLite ledger (created if missing).",
)
@click.option("--max-ticks", type=click.IntRange(min=1), default=200, show_default=True)
@click.option(
    "--arena",
    "arena_ref",
    default="open_field",
    show_default=True,
    help="Arena id (open_field | foundry) or path to an arena contract YAML.",
)
@click.option("--no-color", is_flag=True, default=False, help="Disable ANSI colors.")
@click.option(
    "--llm-persona-a",
    default=None,
    help="Override side A with an LLM persona: berserker|sniper|opportunist.",
)
@click.option(
    "--llm-persona-b",
    default=None,
    help="Override side B's pilot with an LLM persona (berserker|sniper|opportunist).",
)
@click.option(
    "--llm-provider",
    type=click.Choice(["stub", "openai-compat"]),
    default="stub",
    help="LLM provider: stub (deterministic, offline) or openai-compat (real HTTP).",
)
@click.option(
    "--llm-base-url",
    default=None,
    help="OpenAI-compatible base URL (default: http://localhost:11434/v1 for Ollama).",
)
@click.option(
    "--overlay",
    "overlay_refs",
    multiple=True,
    help=(
        "Pilot-spec overlay ref: a YAML file path, or a name resolved to "
        "contracts_data/pilots/overlays/<name>.yaml. Repeatable, at most twice; "
        "seat binding is POSITIONAL — the first ref binds seat A (mech.a.01), the "
        "second binds seat B (mech.b.01). An overlay is minimal pure data "
        "({target, parameters}, e.g. parameters.provider) composed onto its base "
        "pilot spec at load time; the composed spec replaces that seat's "
        "loadout-resolved pilot and MATCH_STARTED records the resolved spec + "
        "overlay content hashes. Supersedes --llm-provider for provider selection."
    ),
)
def run_command(
    loadout_a_path: Path,
    loadout_b_path: Path,
    seed: int,
    ledger_path: Path | None,
    max_ticks: int,
    arena_ref: str,
    no_color: bool,
    llm_persona_a: str | None,
    llm_persona_b: str | None,
    llm_provider: str,
    llm_base_url: str | None,
    overlay_refs: tuple[str, ...],
) -> None:
    """Run a live match between two loadouts (heuristic or LLM pilots)."""
    bus = InProcessEventBus()
    renderer = CliTextRenderer(out=click.get_text_stream("stdout"), color=not no_color)
    renderer.attach(bus)
    # The ledger effect subscribes BEFORE the runner's fold so every event lands
    # in the append-only record in canonical order (a fold that emits derived
    # events mid-handling must not front-run the record — see composition.py).
    ledger: SQLiteLedger | None = None
    if ledger_path is not None:
        ledger = SQLiteLedger(ledger_path)
        bus.subscribe(ledger.append)

    # Overlay-bound pilots (frontier-provider-matrix §2): each --overlay ref is
    # composed onto its base spec at load time, drives that seat's pilot, and
    # records resolved-contract provenance on MATCH_STARTED. Seat binding is
    # positional: first ref -> seat A, second -> seat B.
    if len(overlay_refs) > 2:
        raise click.UsageError(
            f"--overlay may be given at most twice (seat A, then seat B); got "
            f"{len(overlay_refs)} refs"
        )
    persona_flag_of_seat = {"a": llm_persona_a, "b": llm_persona_b}
    overlay_pilots: dict[str, PilotProtocol] = {}
    pilot_records_override: dict[str, ModelSOResolvedPilotRecord] = {}
    if overlay_refs:
        registry = PilotSpecRegistry.load()
        for seat, ref in zip(("a", "b"), overlay_refs, strict=False):
            if persona_flag_of_seat[seat] is not None:
                raise click.UsageError(
                    f"seat {seat.upper()} is bound by BOTH --overlay and "
                    f"--llm-persona-{seat}; pick one binding per seat"
                )
            overlay_id, overlay = _resolve_overlay_ref(ref)
            composed = registry.resolve_overlay(overlay)
            mech_id = f"mech.{seat}.01"
            overlay_pilots[mech_id] = pilot_from_spec(composed)
            pilot_records_override[mech_id] = ModelSOResolvedPilotRecord(
                mech_id=mech_id,
                pilot_spec_id=composed.id,
                pilot_spec_hash=spec_content_hash(composed),
                overlays=(
                    ModelSOAppliedOverlay(
                        overlay_id=overlay_id, overlay_hash=overlay_content_hash(overlay)
                    ),
                ),
            )

    # Build LLM pilot overrides if requested.
    pilots_override: dict[str, PilotProtocol] | None = None
    if llm_persona_a is not None or llm_persona_b is not None:
        from steel_onslaught.llm.pilot import LLMPilot
        from steel_onslaught.llm.schemas import ProtocolLlmClient

        client: ProtocolLlmClient
        if llm_provider == "stub":
            from steel_onslaught.llm.stub import StubLlmClient

            client = StubLlmClient()
        else:
            from steel_onslaught.llm.client_http import OpenAICompatibleClient

            client = OpenAICompatibleClient(base_url=llm_base_url or "http://localhost:11434/v1")
        # The mech_ids are deterministic: f"mech.{side_a}.01" / f"mech.{side_b}.01"
        # (set in MatchRunner.run via _build_mech). Side A = "a", Side B = "b" by default.
        pilots_override = {}
        if llm_persona_a is not None:
            pilots_override["mech.a.01"] = LLMPilot.from_persona_id(
                client=client, persona_id=llm_persona_a
            )
        if llm_persona_b is not None:
            pilots_override["mech.b.01"] = LLMPilot.from_persona_id(
                client=client, persona_id=llm_persona_b
            )

    if overlay_pilots:
        pilots_override = {**(pilots_override or {}), **overlay_pilots}

    match_id = f"match.{ulid.new().str}"
    runner = MatchRunner(
        match_id=match_id,
        seed=seed,
        loadout_a=load_loadout(loadout_a_path),
        loadout_b=load_loadout(loadout_b_path),
        bus=bus,
        max_ticks=max_ticks,
        arena=load_arena(arena_ref),
        pilots_override=pilots_override,
        pilot_records_override=pilot_records_override or None,
    )

    # Wire the scoring reducer + leaderboard projection onto the same bus so
    # every recorded match materialises a leaderboard_entries row — mirroring
    # the ONEX-faithful reducer-wiring in match/composition.py (steps 3-4).
    # Subscriber order stays ledger -> fold -> scoring -> leaderboard. The
    # leaderboard is written into the ledger file itself, so
    # `so leaderboard --ledger <path>` reads it straight back. Only a recorded
    # run is scored: both scoring's replay-validity gate and the projection
    # need the durable event record.
    if ledger_path is not None:
        assert ledger is not None  # created above whenever ledger_path is set
        recorded_ledger = ledger
        scoring = ReducerScoring(
            match_id,
            runner._correlation_id,
            emit=bus.publish,
            replay_validity_check=lambda: verify_replay_validity(
                recorded_ledger, match_id, runner.fold.state
            ),
        )
        bus.subscribe(scoring.handle)

        leaderboard = LeaderboardHandler(ledger_path)

        def _on_match_scored(event: ModelSOEventEnvelope) -> None:
            # Only the scoring reducer's fully-typed (kind-tagged) payload feeds
            # the projection.
            if event.payload.get("kind") == "steel_onslaught.match_scored":
                leaderboard.on_match_scored(event.payload)

        bus.subscribe(_on_match_scored, event_types=[SOEventType.MATCH_SCORED])

    runner.run()
    click.echo(f"match_id: {match_id}", err=True)


@main.command(name="replay")
@click.option("--ledger", "ledger_path", type=_LEDGER_PATH_EXISTING, required=True)
@click.option("--match", "match_id", required=True)
@click.option("--from", "from_tick", type=click.IntRange(min=0), default=None)
@click.option("--to", "to_tick", type=click.IntRange(min=0), default=None)
@click.option("--no-color", is_flag=True, default=False, help="Disable ANSI colors.")
def replay_command(
    ledger_path: Path,
    match_id: str,
    from_tick: int | None,
    to_tick: int | None,
    no_color: bool,
) -> None:
    """Re-emit a recorded match's events through a fresh bus + renderer."""
    ledger = SQLiteLedger(ledger_path)
    bus = InProcessEventBus()
    renderer = CliTextRenderer(out=click.get_text_stream("stdout"), color=not no_color)
    renderer.attach(bus)

    published = 0
    for event in ledger.read_all(match_id):
        if from_tick is not None and event.tick < from_tick:
            continue
        if to_tick is not None and event.tick > to_tick:
            continue
        bus.publish(event)
        published += 1

    if published == 0:
        raise click.ClickException(
            f"no events found for match {match_id!r} in {ledger_path}"
            + (
                f" within tick window [{from_tick}, {to_tick}]"
                if from_tick is not None or to_tick is not None
                else ""
            )
        )


@main.command(name="leaderboard")
@click.option("--ledger", "ledger_path", type=_LEDGER_PATH_EXISTING, required=True)
@click.option("--top", "top_n", type=click.IntRange(min=1), default=10, show_default=True)
def leaderboard_command(ledger_path: Path, top_n: int) -> None:
    """Show the top-N leaderboard entries (draws excluded)."""
    conn = sqlite3.connect(ledger_path)
    try:
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='leaderboard_entries'"
        ).fetchone()
        if table is None:
            raise click.ClickException(
                "no leaderboard data: leaderboard_entries table not found "
                "(score a match first — Task 30 handler materialises it)"
            )
        rows = conn.execute(_LEADERBOARD_TOP_SQL, (top_n,)).fetchall()
    finally:
        conn.close()

    if not rows:
        click.echo("leaderboard is empty")
        return

    click.echo(f"{'#':>3}  {'player':<20} {'score':>8}  {'loadout':<36} {'ticks':>5}  match")
    for rank, (match_id, player, loadout, score, ticks) in enumerate(rows, start=1):
        click.echo(f"{rank:>3}  {player:<20} {score:>8}  {loadout:<36} {ticks:>5}  {match_id}")
