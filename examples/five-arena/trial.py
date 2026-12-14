"""Run matched 5v5 trials, or rebuild an existing local replay offline."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import cover
import draft
import matches
import pilot
import prematch
import presentation

import evidence


def render(report):
    template = presentation.client(Path(__file__).with_name("page.in"))
    pilot.check(template.count("/*REPORT*/") == 1, "Missing replay template marker")
    data = json.dumps(report, separators=(",", ":"), allow_nan=False)
    return template.replace("/*REPORT*/", data.replace("<", r"\u003c"))


def prepare(
    directory,
    seeds,
    live,
    terrain=None,
    map_seed=None,
    wide=False,
    *,
    memory_league=None,
    entrants=None,
):
    """Freeze draws before any calls. Never mix different protocols in one run."""
    path = directory / "league.json"
    desired = pilot.read(draft.ROOT / "league.json")
    saved = prematch.read(path) if path.exists() else None
    if wide or (saved and saved["version"] == "five-wide.v1"):
        if any(value is not None for value in (seeds, terrain, map_seed)):
            raise ValueError("The wide preset fixes both squad and map seeds")
        desired.update(pilot.read(draft.ROOT / "wide.json"))
    if terrain is None and map_seed is not None:
        raise ValueError("Choose a terrain style for the map seed")
    if terrain == "classic" and map_seed is not None:
        raise ValueError("Classic terrain has no random seed")
    if terrain is not None and terrain != "classic":
        if map_seed is None:
            raise ValueError("Choose a map seed for generated terrain")
        cover.walls(terrain, map_seed)
        desired.update(terrain=terrain, mapSeed=map_seed)
    if seeds is not None:
        if len(set(seeds)) != len(seeds) or not seeds:
            raise ValueError("Provide distinct seeds")
        for seed in seeds:
            draft.spec(seed, True)
        desired.update(seeds=seeds, matchSeeds=seeds)

    if saved is not None:
        if terrain is None and "terrain" in saved and "mapSeeds" not in desired:
            cover.walls(saved["terrain"], saved["mapSeed"])
            desired.update(terrain=saved["terrain"], mapSeed=saved["mapSeed"])
        if seeds is None and "mapSeeds" not in desired:
            desired.update(seeds=saved["seeds"], matchSeeds=saved["matchSeeds"])
        base = {k: v for k, v in saved.items() if k != "memory"}
        pilot.check(
            prematch.encode(base) == prematch.encode(desired),
            "League changed. Use a fresh output directory.",
        )
    elif live:
        directory.mkdir(exist_ok=True, mode=0o700, parents=True)
        pilot.check(not (directory / "private").exists(), "Missing league in existing run")
    else:
        raise FileNotFoundError("No saved league. Use --live to start a trial.")
    if memory_league is not None or entrants is not None or (saved and "memory" in saved):
        prematch.check_exports(directory, (memory_league, entrants))
    pilot.ROOT = directory / "private"
    draft.CFG.clear()
    draft.CFG.update(desired)
    admission = prematch.register(pilot.ROOT, desired, draft.jobs(), memory_league, entrants, saved)
    if saved is None:
        pilot.write(path, desired)
    draft.CFG.update(desired)
    return admission


def hold_purchases(source):
    """Copy only validated shop decisions, never a turn, from the classic experiment."""
    pilot.check("terrain" in draft.CFG, "Choose a generated map for a rematch")
    destination = pilot.ROOT
    pilot.check(
        not (source / "private" / "memory").exists(), "Cannot reuse memory-league purchases"
    )
    if (destination / "held.json").exists():
        pilot.check(
            pilot.read(destination / "held.json") == shop_ids(source / "private"),
            "Different purchases",
        )
        return
    pilot.check(not destination.exists(), "Rematches require a fresh directory")
    with TemporaryDirectory(dir=destination.parent) as tmp:
        saved = Path(tmp) / "private"
        saved.mkdir(mode=0o700)
        ids = shop_ids(source / "private")
        for draw, side in draft.jobs():
            case = draw["id"]
            stage = "shop-" + side
            old = source / "private" / draft.spec(draw["seed"], draw["veil"])["id"] / stage
            new = saved / case / stage
            run = Path("store/runs") / ids[case][side]
            (new / run).mkdir(parents=True)
            for name in (
                "accepted.json",
                "input.json",
                "schema.json",
                run / "receipt.json",
                run / "result.txt",
            ):
                copyfile(old / name, new / name)
        pilot.write(saved / "held.json", ids)
        saved.rename(destination)


def shop_ids(root, classic=True):
    previous = pilot.ROOT
    pilot.ROOT = root
    try:
        ids = {}
        for draw, side in draft.jobs():
            original = draft.spec(draw["seed"], draw["veil"]) if classic else draw
            pilot.check(draft.shop(original, side) == draft.shop(draw, side), "Changed offer")
            record = draft.buy(original, side, False)
            ids.setdefault(draw["id"], {})[side] = record["receipt"]["runId"]
        return ids
    finally:
        pilot.ROOT = previous


def run(
    directory,
    seeds=None,
    live=False,
    workers=2,
    snapshot=False,
    terrain=None,
    map_seed=None,
    reuse_shops=None,
    wide=False,
    *,
    memory_league=None,
    entrants=None,
    expected_commitment=None,
):
    pilot.check(not (live and snapshot), "Snapshots must be offline")
    if reuse_shops is not None and (memory_league is not None or entrants is not None):
        raise ValueError("Memory leagues require fresh purchases")
    admission = prepare(
        directory,
        seeds,
        live,
        terrain,
        map_seed,
        wide,
        memory_league=memory_league,
        entrants=entrants,
    )
    if expected_commitment is not None:
        pilot.check(
            admission and draft.CFG["memory"]["commitment"] == expected_commitment,
            "Does not match the referee's starting commitment",
        )
    if admission:
        print("Starting memory commitment", draft.CFG["memory"]["commitment"], flush=True)
    request = admission or pilot.request
    if admission and (reuse_shops is not None or (pilot.ROOT / "held.json").exists()):
        raise ValueError("Memory leagues require fresh purchases")
    if live:
        jobs = list(draft.jobs())
        # Validate every draw before looking up or dispatching even the first purchase.
        for draw, _ in jobs:
            matches.validate_live(draw)
    if reuse_shops is not None:
        pilot.check(live, "Reusing purchases is only available with --live")
        hold_purchases(reuse_shops)
    held = pilot.ROOT / "held.json"
    if held.exists():
        pilot.check(pilot.read(held) == shop_ids(pilot.ROOT, False), "Held purchases differ")
    elif live:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = [
                pool.submit(
                    draft.buy,
                    draw,
                    side,
                    not (pilot.ROOT / draw["id"] / "match.sqlite3").exists(),
                    request,
                )
                for draw, side in jobs
            ]
            for job in as_completed(pending):
                job.result()
    draws = [
        draft.league_draw(seed, veil) for seed in draft.CFG["matchSeeds"] for veil in (True, False)
    ]
    if snapshot:
        draws = [d for d in draws if (pilot.ROOT / d["id"] / "progress.json").is_file()]
        pilot.check(draws, "No completed turns yet")
    report = matches.run(draws, live, workers, snapshot, request=request)
    report["heldPurchases"] = held.exists()
    report["analysis"] = evidence.summarize(report)
    html = render(report)
    public = directory / ("snapshot" if snapshot else "replay")
    public.mkdir(exist_ok=True)
    pilot.write(public / "results.json", report)
    tmp = public / "index.tmp"
    tmp.write_text(html)
    tmp.replace(public / "index.html")
    print(len(report["receipts"]), "decisions across", len(draws), "matches")
    print((public / "index.html").resolve().as_uri())
    return report


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path, required=True, help="One directory per experiment")
    args.add_argument("--seed", action="append", type=int, help="Play a pair per seed")
    mode = args.add_mutually_exclusive_group()
    mode.add_argument(
        "--snapshot", action="store_true", help="Replay only fully locked turns so far"
    )
    mode.add_argument("--live", action="store_true", help="Dispatch missing decisions via ONEX")
    args.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    args.add_argument(
        "--wide",
        action="store_true",
        help="Run two fixed Scatter pairs on a 64x64 map for up to 40 turns",
    )
    args.add_argument("--terrain", choices=cover.STYLES)
    args.add_argument("--map-seed", type=int)
    args.add_argument(
        "--reuse-shops", type=Path, help="Reuse validated purchases from a classic run"
    )
    args.add_argument("--memory-league", type=Path, help="League starting-memory rules")
    args.add_argument("--entrants", type=Path, help="Private team memory declarations")
    args.add_argument(
        "--audit-memory",
        nargs=2,
        metavar=("CASE", "SIDE"),
        help="Verify offline and write one private starting-memory audit",
    )
    args.add_argument(
        "--expected-commitment", help="Check the original referee commitment on replay"
    )
    options = args.parse_args()
    if options.expected_commitment and options.live:
        args.error("--expected-commitment is for offline verification")
    if options.audit_memory and (options.live or options.snapshot):
        args.error("--audit-memory requires a complete offline replay")
    report = run(
        options.out.resolve(),
        options.seed,
        options.live,
        options.workers,
        options.snapshot,
        options.terrain,
        options.map_seed,
        options.reuse_shops,
        options.wide,
        memory_league=options.memory_league,
        entrants=options.entrants,
        expected_commitment=options.expected_commitment,
    )

    if options.audit_memory:
        case, side = options.audit_memory
        detail = prematch.audit(pilot.ROOT, report, case, side)
        path = pilot.ROOT / "memory" / case / f"{side}.audit.json"
        pilot.write(path, detail)
        print("Private referee audit", path)


if __name__ == "__main__":
    main()
