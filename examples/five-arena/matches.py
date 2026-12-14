"""Fresh ONEX matches, or full offline reconstruction from durable game receipts."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing

import arena
import draft
import opening
import pilot
import prematch
from draft import CFG, SIDES
from session import FiveSession

from steel_onslaught.v2.squad_workflow.durable import MissingMatchError


def log(record, case, stage):
    proof = record["receipt"]
    root = pilot.ROOT / case / stage
    folder = root / "store/runs" / pilot.receipt_id(proof["runId"])
    contract = pilot.read(root / "input.json")
    # Controllers can wrap pilot.request to inject registered memory. Bind
    # their returned choices to the actual final receipt before admission.
    pilot.check(
        record == pilot.accepted(folder, contract["prompt"], contract["schema"]),
        "Controller output differs from the validated ONEX receipt",
    )
    native = pilot.read(folder / "receipt.json")
    body = native["receipt"]["result"]["terminal_payload"]["payload"]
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


def _prompt(session, state, side, hidden, view, menu):
    text, schema = arena.brief(
        state, session.draw, session.kits, side, view, hidden, menu, config=session.config
    )
    return session.match_id, f"round-{state.number:02}-{side}", text, schema


def _recorded(request, prompt, choices, run_id):
    """Revalidate the original ONEX envelope without repeating inference."""
    record = request(*prompt, live=False)
    pilot.check(
        record["receipt"]["runId"] == run_id and record["answer"] == choices,
        "Delegation receipt differs from the committed lock",
    )
    return log(record, *prompt[:2])


def _history(session, frames, request):
    for frame in frames:
        state = arena.rules.State.model_validate(frame["before"])
        for side in SIDES:
            view = frame["views"][side]
            menu = arena.options(state, session.draw, side, view)
            prompt = _prompt(session, state, side, frame["cloaked"], view, menu)
            labels = {unit: frame["choices"][unit] for unit in menu}
            yield _recorded(request, prompt, labels, frame["calls"][side])


def _lock_turn(session, pool, request, live):
    """Fan out only missing seats. Commit a valid team even if its peer fails."""
    state = session.state
    hidden, views, menus = session.prepared
    prompts = {
        side: _prompt(session, state, side, hidden, views[side], menus[side]) for side in SIDES
    }
    # Authenticate any existing lock before asking the remaining captain.
    receipts = {
        side: _recorded(request, prompts[side], labels, session.calls[side])
        for side, labels in session.locked.items()
    }
    if session.pending_resolution is not None:
        # A crash can leave two durable locks without an outcome. Both proofs
        # above must match before the writer can finish this exact turn.
        session.resolve_pending()
        return [receipts[side] for side in SIDES]

    def decide(prompt):
        # Treat a failed response check as a failure of this captain. Keep
        # ledger writes on the caller thread where a storage fault stops play.
        record = request(*prompt, live=live)
        return record, log(record, *prompt[:2])

    jobs = {pool.submit(decide, prompts[s]): s for s in SIDES if s not in receipts}
    for job in as_completed(jobs):
        if job.exception() is not None:
            continue
        side = jobs[job]
        record, receipts[side] = job.result()
        session.submit(
            side,
            record["answer"],
            turn=state.number,
            command_id=f"team-{state.number}-{side}",
            call_id=record["receipt"]["runId"],
        )
    # Report provider failures after admitting all successful results.
    for job in jobs:
        job.result()
    return [receipts[side] for side in SIDES]


def validate_live(draw):
    """A published projection without its journal can only be replayed offline."""
    opening.validate_draw(draw)
    root = pilot.ROOT / draw["id"]
    if not (root / "match.sqlite3").is_file() and (
        (root / "progress.json").exists() or (root / "terminal.json").exists()
    ):
        raise MissingMatchError("Published match has no ledger. Use offline replay.")


def play(draw, live, pool, snapshot=False, request=None):
    pilot.check(not (live and snapshot), "Snapshots must be offline")
    if live:
        validate_live(draw)
    else:
        opening.validate_draw(draw)
    request = request or pilot.request
    name = draw["id"]
    root = pilot.ROOT / name
    equipment = {s: draft.buy(draw, s, False, request) for s in SIDES}
    for side, record in equipment.items():
        log(record, name, f"shop-{side}")
    kits = {s: item["answer"]["kit"] for s, item in equipment.items()}
    context = {"shops": {s: item["receipt"]["runId"] for s, item in equipment.items()}}
    path = root / "match.sqlite3"
    progress = pilot.read(root / "progress.json") if snapshot else None
    limit = len(progress["rounds"]) if snapshot else None
    stored = path.exists()
    if stored:
        try:
            match = FiveSession.resume(name, path=path, recover=live, defer_resolution=live)
        except MissingMatchError:
            # The file and schema can survive a crash before the opening append.
            # Never turn a missing journal for an existing result into a new match.
            if not live or (root / "progress.json").exists() or (root / "terminal.json").exists():
                raise
            stored = False
    if not stored:
        # Older recordings have only validated captain receipts. Import in
        # memory on offline replay, leaving the source archive untouched.
        match = FiveSession.create(
            draw, kits, match_id=name, path=path if live else ":memory:", context=context
        )
    with closing(match):
        pilot.check(
            match.draw == draw and match.kits == kits and match.context == context,
            "Delegated match differs from the sealed opening",
        )
        frames = match.rounds[:limit]
        game = dict(
            draw=draw,
            kits=kits,
            board=match.board,
            initial=match.manifest.initial.model_dump(mode="json"),
            rounds=frames,
        )
        evidence = list(_history(match, frames, request))
        if stored and not live:
            # A snapshot can request any published prefix, never an unpaired response.
            pilot.check(
                len(frames) == limit if snapshot else match.state.winner is not None,
                "No committed outcome for the requested replay",
            )
        if live and frames and not match.locked:
            # Repair a lost post-commit publication without advancing the game.
            pilot.write(root / "progress.json", game)
        while match.state.winner is None and (limit is None or len(frames) < limit):
            evidence.extend(_lock_turn(match, pool, request, live))
            frames.append(match.rounds[-1])
            if live:
                pilot.write(root / "progress.json", game)
                state = match.state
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
            pilot.check(
                prematch.encode(progress) == prematch.encode(game), "Progress differs from replay"
            )
        elif live:
            pilot.write(root / "terminal.json", game)
        elif (root / "terminal.json").exists():
            saved = pilot.read(root / "terminal.json")
            pilot.check(
                prematch.encode(saved) == prematch.encode(game), "Saved match differs from replay"
            )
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
