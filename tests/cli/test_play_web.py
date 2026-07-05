"""`so play-web` — a LIVE human-vs-AI register match driven over the WebSocket.

The exit-bar proof for the browser lane, without a real browser: a Python
WebSocket client plays the human seat exactly the way the frontend will —
it receives the match event stream, and each time its seat is dealt a hand it
thin-publishes a plan-commit command over the same socket. The ingress validates
the command onto the blocked ``BrowserHumanPilot.program`` and the round
resolves. The recorded ledger then proves human ``PLAN_COMMITTED`` (confidence 1,
the human-exemplar axis source), register resolution, and clean replay validity.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import websockets

from steel_onslaught.bus.in_process import InProcessEventBus
from steel_onslaught.cli.play_web import build_live_match, serve_live_match
from steel_onslaught.events.envelope import ModelSOEventEnvelope, SOEventType
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from steel_onslaught.match.state import SOMatchStatus
from steel_onslaught.pilots.browser_human import PLAN_COMMAND_KIND, BrowserHumanPilot
from steel_onslaught.replay.engine import ReplayEngine

LOADOUT_A = "contracts_data/loadouts/example_aggressive_light.yaml"
LOADOUT_B = "contracts_data/loadouts/example_predictive_heavy.yaml"

_RECV_TIMEOUT = 8.0


async def _play_human_seat(url: str, *, seat: str) -> list[str]:
    """Drive the human seat like the frontend: commit a full register program on
    every hand dealt to this seat. Returns the raw error codes received (empty
    on a clean run)."""
    rejections: list[str] = []
    async with websockets.connect(url) as ws:
        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=_RECV_TIMEOUT)
            except websockets.ConnectionClosed:
                # The match ended (the engine blocks on every commit, so all
                # rounds were committed before the server closed) — the server's
                # bridge.stop() closed the socket before we read MATCH_ENDED.
                break
            frame = json.loads(raw)
            kind = frame.get("kind")
            if kind == "steel_onslaught.plan_rejected":
                rejections.append(frame.get("error", "?"))
                continue
            env = ModelSOEventEnvelope.model_validate_json(raw)
            if env.event_type is SOEventType.HAND_DEALT and env.payload.get("seat") == seat:
                card_ids = env.payload["card_ids"]
                command = {
                    "kind": PLAN_COMMAND_KIND,
                    "seat": seat,
                    "registers": [
                        {"register_index": i, "card_id": cid} for i, cid in enumerate(card_ids)
                    ],
                }
                await ws.send(json.dumps(command))
            elif env.event_type is SOEventType.MATCH_ENDED:
                break
    return rejections


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_browser_match_records_human_plan_and_replays_cleanly(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "live.sqlite"
    bus = InProcessEventBus()
    # A generous timeout is a safety net only: the client commits every round, so
    # the fallback should never fire (asserted below via confidence).
    human = BrowserHumanPilot(timeout_seconds=6.0)
    runner, match_id = build_live_match(
        loadout_a_path=Path(LOADOUT_A),
        loadout_b_path=Path(LOADOUT_B),
        seed=20260705,
        seat="a",
        arena_ref="open_field",
        round_length=5,
        max_ticks=10,
        ledger_path=ledger_path,
        bus=bus,
        human=human,
        opponent=None,  # loadout-resolved heuristic — deterministic, offline
    )

    loop = asyncio.get_running_loop()
    port_ready: asyncio.Future[int] = loop.create_future()
    serve_task = asyncio.create_task(
        serve_live_match(runner, bus, human, host="127.0.0.1", port=0, port_ready=port_ready)
    )
    try:
        port = await asyncio.wait_for(port_ready, timeout=_RECV_TIMEOUT)
        rejections = await _play_human_seat(f"ws://127.0.0.1:{port}", seat="a")
        state, _ = await asyncio.wait_for(serve_task, timeout=_RECV_TIMEOUT)
    finally:
        if not serve_task.done():
            serve_task.cancel()

    assert state.status is SOMatchStatus.ENDED
    assert rejections == [], f"unexpected ingress rejections: {rejections}"

    events = list(SQLiteLedger(ledger_path).read_all(match_id))

    # The human's browser commits are recorded as first-class PLAN_COMMITTED
    # events at full confidence — the human-exemplar axis source.
    human_plans = [
        e
        for e in events
        if e.event_type is SOEventType.PLAN_COMMITTED and e.subject.mech_id == "mech.a.01"
    ]
    assert human_plans, "no human PLAN_COMMITTED recorded from the browser lane"
    browser_committed = [
        e
        for e in human_plans
        if e.payload["confidence"] == 1.0 and "browser" in (e.payload["rationale"] or "")
    ]
    assert browser_committed, "no full-confidence browser commit recorded (all fallbacks?)"
    for e in browser_committed:
        assert all(reg["card_id"] for reg in e.payload["registers"])

    # Register resolution actually drove the match.
    assert [e for e in events if e.event_type is SOEventType.REGISTER_RESOLVED]

    # Replay honesty: the scoring gate passed at record time, and an independent
    # reconstruction reaches the recorded terminal state — recorded browser plans
    # are replayed, never re-solicited.
    scored = [
        e
        for e in events
        if e.event_type is SOEventType.MATCH_SCORED
        and e.payload.get("kind") == "steel_onslaught.match_scored"
    ]
    assert len(scored) == 1
    assert all(block["replay_validity"] == 1 for block in scored[0].payload["scores"].values())

    final_tick = max(e.tick for e in events)
    replayed = ReplayEngine(SQLiteLedger(ledger_path), match_id).reconstruct_at_tick(final_tick)
    assert replayed.status is SOMatchStatus.ENDED
    assert replayed.tick == final_tick
