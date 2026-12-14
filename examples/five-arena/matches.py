"""Fresh ONEX matches, or full offline reconstruction from durable game receipts."""

import json
from concurrent.futures import ThreadPoolExecutor, as_completed

import arena
import draft
import pilot
from draft import CFG, SIDES


def log(record, case, stage):
    proof = record["receipt"]
    folder = pilot.ROOT / case / stage / "store/runs" / proof["runId"]
    native = pilot.read(folder / "receipt.json")
    body = native["receipt"]["result"]["terminal_payload"]["payload"]
    pilot.check(
        not body["truncated"] and body["escalation_count"] == 0,
        "Unexpected route or truncation",
    )
    if "memory" in CFG:
        # Neither an unsalted prompt digest nor token usage belongs in the public replay.
        return dict(
            case=case,
            stage=stage,
            runId=proof["runId"],
            correlationId=proof["correlationId"],
            answer=record["answer"],
        )
    return dict(
        proof,
        case=case,
        stage=stage,
        tokens=record["tokens"],
        answer=record["answer"],
        latencyMs=body["metrics"]["latency_ms"],
        lane=native["lane"],
        locus=native["locus"],
    )


def render_shop(draw, side, record):
    return dict(
        seed=draw["seed"],
        side=side,
        tested=side == draw["tested"],
        kit=record["answer"]["kit"],
        draw=draw,
        runId=record["receipt"]["runId"],
        case=draw["id"],
    )


def play(draw, live, pool, snapshot=False, request=None):
    request = request or pilot.request
    name = draw["id"]
    equipment = {s: draft.buy(draw, s, False, request) for s in SIDES}
    kits = {s: item["answer"]["kit"] for s, item in equipment.items()}
    board, state = arena.opening(draw, kits)
    frames = []
    evidence = []
    game = dict(
        draw=draw,
        kits=kits,
        board=board,
        initial=state.model_dump(mode="json"),
        rounds=frames,
    )
    if snapshot:
        pilot.check(not live, "Snapshots must be offline")
        # Only replay after both orders are sealed. Never include a lone lock.
        progress = pilot.read(pilot.ROOT / name / "progress.json")
    while state.winner is None:
        if snapshot and len(frames) == len(progress["rounds"]):
            break
        prepared = arena.prepare(state, draw, kits, frames[-1] if frames else None)
        hidden, views, menus = prepared
        tasks = {}
        for side in SIDES:
            stage = f"round-{state.number:02}-{side}"
            text, schema = arena.brief(state, draw, kits, side, views[side], hidden, menus[side])
            tasks[side] = (
                stage,
                pool.submit(request, name, stage, text, schema, live),
            )
        results = {}
        for side, (stage, job) in tasks.items():
            rec = results[side] = job.result()
            evidence.append(log(rec, name, stage))
        state, frame = arena.advance(
            state,
            draw,
            kits,
            prepared,
            {s: rec["answer"] for s, rec in results.items()},
        )
        frame["calls"] = {s: r["receipt"]["runId"] for s, r in results.items()}
        frames.append(frame)
        if live:
            pilot.write(pilot.ROOT / name / "progress.json", game)
            print(
                "locked",
                name,
                len(frames),
                dict(state.scores),
                len(state.living),
                state.winner,
                flush=True,
            )
    if snapshot:
        pilot.check(progress == json.loads(json.dumps(game)), "Progress differs from replay")
    elif live:
        pilot.write(pilot.ROOT / name / "terminal.json", game)
    elif (pilot.ROOT / name / "terminal.json").exists():
        saved = pilot.read(pilot.ROOT / name / "terminal.json")
        pilot.check(saved == json.loads(json.dumps(game)), "Saved match differs from replay")
    return game, evidence


def run(draws, live, workers, snapshot=False, *, request=None):
    records = []
    shops = []
    games = []
    with (
        ThreadPoolExecutor(max_workers=workers) as calls,
        ThreadPoolExecutor(max_workers=4) as teams,
    ):
        todo = {teams.submit(play, d, live, calls, snapshot, request): d for d in draws}
        for task in as_completed(todo):
            game, receipts = task.result()
            games.append(game)
            records.extend(receipts)
            print(
                "replayed" if snapshot else "complete",
                game["draw"]["id"],
                game["kits"],
                len(game["rounds"]),
                game["rounds"][-1]["after"]["reason"],
                flush=True,
            )
    for d, s in draft.jobs():
        rec = draft.buy(d, s, False, request)
        shops.append(render_shop(d, s, rec))
        records.append(log(rec, d["id"], "shop-" + s))
    records.sort(key=lambda r: (r["case"], r["stage"]))
    games.sort(key=lambda g: (g["draw"]["seed"], not g["draw"]["veil"]))
    pilot.check(
        len({r["runId"] for r in records})
        == len({r["correlationId"] for r in records})
        == len(records),
        "Duplicated call",
    )
    return dict(protocol=dict(CFG), shops=shops, games=games, receipts=records)
