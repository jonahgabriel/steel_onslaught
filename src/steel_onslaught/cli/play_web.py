"""`so play-web` — the browser person-vs-AI register lane (card doc: "Person vs AI").

Runs ONE live Phase-2 register match with a human on one seat, driven from the
browser over the existing WebSocket bridge, against the other seat's pilot
(loadout-resolved heuristic, or an LLM persona). The match is turn-based by
nature: at each plan phase the engine BLOCKS on the human seat's
``BrowserHumanPilot.program`` while the browser programs its registers and
thin-publishes a plan-commit command; an ingress handler validates that command
onto the match and unblocks the round.

Architecture (no bespoke endpoint, no new primitive):
- events OUT: the ``WebSocketBridge`` fans every published envelope to every
  connected client, byte-identically — the same bridge ``so serve`` replays over;
- commands IN: the bridge's ingress lane routes each inbound frame to
  ``BrowserHumanPilot.submit_command``, which validates it against the open plan
  phase and enqueues the committed plan (or replies with a rejection code);
- the synchronous match runs on a worker thread so the asyncio server keeps
  pumping events out and commands in while the match thread blocks on the human.

The recorded ledger is completely normal: same event types, same fold, same
replay-validity gate. The human's committed plan is a first-class
``PLAN_COMMITTED`` event (the human-exemplar axis source); replay reads it and
never re-solicits the browser.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import click
import ulid

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.cli.serve import DEFAULT_WS_HOST, DEFAULT_WS_PORT, WebSocketBridge
from steel_onslaught.contracts.arena import load_arena
from steel_onslaught.contracts.pilot_overlay import (
    ModelSOResolvedPilotRecord,
    spec_content_hash,
)
from steel_onslaught.contracts.pilot_registry import PilotSpecRegistry
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.runner import MatchRunner, load_loadout
from steel_onslaught.match.state import ModelSOMatchState
from steel_onslaught.pilots.browser_human import BrowserHumanPilot
from steel_onslaught.pilots.schemas import PilotProtocol
from steel_onslaught.projections.leaderboard.handler import LeaderboardHandler
from steel_onslaught.reducers.scoring import ReducerScoring, verify_replay_validity

_LOADOUT_PATH = click.Path(exists=True, dir_okay=False, path_type=Path)

# The committed human pilot spec (archetype: human) — the SAME provenance record
# `so play` pins, so a browser-human match is also flagged human and mechanically
# refused by pre-registered batteries.
HUMAN_SPEC_ID = "pilot.template.human"


def build_live_match(
    *,
    loadout_a_path: Path,
    loadout_b_path: Path,
    seed: int,
    seat: str,
    arena_ref: str,
    round_length: int,
    max_ticks: int,
    ledger_path: Path | None,
    bus: InProcessEventBus,
    human: BrowserHumanPilot,
    opponent: PilotProtocol | None = None,
) -> tuple[MatchRunner, str]:
    """Construct the register-mode runner with the browser human on ``seat``.

    Pure construction (no I/O beyond wiring subscribers): the caller owns the
    server lifecycle and the worker thread. Returns ``(runner, match_id)``.
    """
    ledger: SQLiteLedger | None = None
    if ledger_path is not None:
        # The match runs on a worker thread while the asyncio server pumps I/O;
        # the ledger connection is opened here but appended-to on that worker
        # thread (single-writer, no concurrent access) — see serve_live_match.
        ledger = SQLiteLedger(ledger_path, allow_cross_thread=True)
        bus.subscribe(ledger.append)

    registry = PilotSpecRegistry.load()
    human_spec = registry.get(HUMAN_SPEC_ID)
    if human_spec is None:
        raise click.ClickException(
            f"human pilot spec {HUMAN_SPEC_ID!r} is not registered under "
            f"contracts_data/pilots/ — the committed contract is missing"
        )
    human_mech = f"mech.{seat}.01"
    opponent_seat = "b" if seat == "a" else "a"
    opponent_mech = f"mech.{opponent_seat}.01"

    pilots_override: dict[str, PilotProtocol] = {human_mech: human}
    if opponent is not None:
        pilots_override[opponent_mech] = opponent
    pilot_records_override = {
        human_mech: ModelSOResolvedPilotRecord(
            mech_id=human_mech,
            pilot_spec_id=human_spec.id,
            pilot_spec_hash=spec_content_hash(human_spec),
            overlays=(),
        )
    }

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
        pilot_records_override=pilot_records_override,
        registers_enabled=True,
        round_length=round_length,
    )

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
        leaderboard = LeaderboardHandler(ledger_path, allow_cross_thread=True)

        def _on_match_scored(event: ModelSOEventEnvelope) -> None:
            if event.payload.get("kind") == "steel_onslaught.match_scored":
                leaderboard.on_match_scored(event.payload)

        bus.subscribe(_on_match_scored, event_types=[SOEventType.MATCH_SCORED])

    return runner, match_id


async def serve_live_match(
    runner: MatchRunner,
    bus: InProcessEventBus,
    human: BrowserHumanPilot,
    *,
    host: str,
    port: int,
    wait_for_client: bool = True,
    port_ready: asyncio.Future[int] | None = None,
) -> tuple[ModelSOMatchState, int]:
    """Serve one live register match; return ``(final_state, bound_port)``.

    Binds the bridge (events out + command ingress in), optionally waits for a
    browser to connect so it sees ``MATCH_STARTED``, runs the synchronous match
    on a worker thread, and pumps the event loop until the match terminates. The
    bound port is returned so an ephemeral-port (``port=0``) caller can dial it;
    ``port_ready`` is resolved with the bound port the moment the server binds,
    so a caller that must connect *before* the match starts (the server waits for
    a client) can learn the port without a deadlock.
    """
    bridge = WebSocketBridge(bus, host=host, port=port, on_client_message=human.submit_command)
    await bridge.start()
    bound_port = bridge.port
    if port_ready is not None and not port_ready.done():
        port_ready.set_result(bound_port)
    try:
        if wait_for_client:
            await bridge.wait_for_client()

        state_box: dict[str, ModelSOMatchState] = {}
        error_box: dict[str, BaseException] = {}

        def _run() -> None:
            try:
                state_box["state"] = runner.run()
            except BaseException as exc:  # surfaced to the caller; never swallowed
                error_box["error"] = exc

        thread = threading.Thread(target=_run, name="so-live-match", daemon=True)
        thread.start()
        while thread.is_alive():
            await asyncio.sleep(0.02)
        thread.join()
        if "error" in error_box:
            raise error_box["error"]
        return state_box["state"], bound_port
    finally:
        await bridge.stop()


@click.command(name="play-web")
@click.option("--loadout-a", "loadout_a_path", type=_LOADOUT_PATH, required=True)
@click.option("--loadout-b", "loadout_b_path", type=_LOADOUT_PATH, required=True)
@click.option("--seed", type=click.IntRange(min=0), required=True)
@click.option(
    "--seat",
    type=click.Choice(["a", "b"]),
    default="a",
    show_default=True,
    help="Which seat the human pilots from the browser; the other seat runs its "
    "loadout-resolved pilot (or --opponent-persona).",
)
@click.option(
    "--ledger-path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Append every event to this SQLite ledger (created if missing).",
)
@click.option("--max-ticks", type=click.IntRange(min=1), default=60, show_default=True)
@click.option(
    "--round-length",
    type=click.IntRange(min=1),
    default=5,
    show_default=True,
    help="Register-round cadence (design's canonical R): one plan phase every N ticks.",
)
@click.option(
    "--arena",
    "arena_ref",
    default="open_field",
    show_default=True,
    help="Arena id (open_field | foundry) or path to an arena contract YAML.",
)
@click.option("--host", default=DEFAULT_WS_HOST, show_default=True)
@click.option("--port", type=click.IntRange(min=0), default=DEFAULT_WS_PORT, show_default=True)
@click.option(
    "--opponent-persona",
    default=None,
    help="Run the opponent seat as an LLM persona (berserker|sniper|opportunist) "
    "instead of the loadout-resolved heuristic.",
)
@click.option(
    "--llm-provider",
    type=click.Choice(["stub", "openai-compat"]),
    default="stub",
    show_default=True,
    help="LLM provider for --opponent-persona: stub (deterministic, offline) or "
    "openai-compat (real HTTP).",
)
@click.option(
    "--llm-base-url",
    default=None,
    help="OpenAI-compatible base URL for --opponent-persona with openai-compat.",
)
@click.option(
    "--plan-timeout",
    type=click.FloatRange(min=0),
    default=None,
    help="Seconds to wait for a browser plan commit before falling back to a "
    "deterministic highest-priority fill. Default: wait indefinitely.",
)
def play_web_command(
    loadout_a_path: Path,
    loadout_b_path: Path,
    seed: int,
    seat: str,
    ledger_path: Path | None,
    max_ticks: int,
    round_length: int,
    arena_ref: str,
    host: str,
    port: int,
    opponent_persona: str | None,
    llm_provider: str,
    llm_base_url: str | None,
    plan_timeout: float | None,
) -> None:
    """Play one register match in the browser against the configured opponent."""
    bus = InProcessEventBus()
    human = BrowserHumanPilot(timeout_seconds=plan_timeout)

    opponent: PilotProtocol | None = None
    if opponent_persona is not None:
        from steel_onslaught.llm.pilot import LLMPilot
        from steel_onslaught.llm.schemas import ProtocolLlmClient

        client: ProtocolLlmClient
        if llm_provider == "stub":
            from steel_onslaught.llm.stub import StubLlmClient

            client = StubLlmClient()
        else:
            from steel_onslaught.llm.client_http import OpenAICompatibleClient

            client = OpenAICompatibleClient(base_url=llm_base_url or "http://localhost:11434/v1")
        opponent = LLMPilot.from_persona_id(client=client, persona_id=opponent_persona)

    runner, match_id = build_live_match(
        loadout_a_path=loadout_a_path,
        loadout_b_path=loadout_b_path,
        seed=seed,
        seat=seat,
        arena_ref=arena_ref,
        round_length=round_length,
        max_ticks=max_ticks,
        ledger_path=ledger_path,
        bus=bus,
        human=human,
        opponent=opponent,
    )

    click.echo(
        f"you pilot seat {seat.upper()} (mech.{seat}.01) from the browser — "
        f"connect the frontend to ws://{host}:{port}",
        err=True,
    )
    state, _ = asyncio.run(serve_live_match(runner, bus, human, host=host, port=port))
    click.echo(f"match_id: {match_id}", err=True)
    click.echo(f"final: {state.status.value} at tick {state.tick}", err=True)


__all__ = ["build_live_match", "play_web_command", "serve_live_match"]
