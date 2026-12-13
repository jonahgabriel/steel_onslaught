"""Run matched 5v5 trials, or rebuild an existing local replay offline."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import draft
import matches
import pilot

import evidence


def render(report):
    template = Path(__file__).with_name("page.in").read_text()
    pilot.check(template.count("/*REPORT*/") == 1, "Missing replay template marker")
    data = json.dumps(report, separators=(",", ":"), allow_nan=False)
    return template.replace("/*REPORT*/", data.replace("<", r"\u003c"))


def prepare(directory, seeds, live):
    """Freeze draws before any calls. Never mix different protocols in one run."""
    path = directory / "league.json"
    desired = draft.CFG.copy()
    if seeds is not None:
        if len(set(seeds)) != len(seeds) or not seeds:
            raise ValueError("Provide distinct seeds")
        for seed in seeds:
            draft.spec(seed, True)
        desired.update(seeds=seeds, matchSeeds=seeds)

    if path.exists():
        saved = pilot.read(path)
        if seeds is None:
            desired.update(seeds=saved["seeds"], matchSeeds=saved["matchSeeds"])
        pilot.check(saved == desired, "League changed. Use a fresh output directory.")
    elif live:
        directory.mkdir(exist_ok=True, mode=0o700, parents=True)
        pilot.check(not (directory / "private").exists(), "Missing league in existing run")
        pilot.write(path, desired)
    else:
        raise FileNotFoundError("No saved league. Use --live to start a trial.")
    pilot.ROOT = directory / "private"
    draft.CFG.update(desired)


def run(directory, seeds=None, live=False, workers=2, snapshot=False):
    pilot.check(not (live and snapshot), "Snapshots must be offline")
    prepare(directory, seeds, live)
    if live:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = [pool.submit(draft.buy, draw, side, True) for draw, side in draft.jobs()]
            for job in as_completed(pending):
                job.result()
    draws = [draft.spec(seed, veil) for seed in draft.CFG["matchSeeds"] for veil in (True, False)]
    if snapshot:
        draws = [d for d in draws if (pilot.ROOT / d["id"] / "progress.json").is_file()]
        pilot.check(draws, "No completed turns yet")
    report = matches.run(draws, live, workers, snapshot)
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
    options = args.parse_args()
    run(options.out.resolve(), options.seed, options.live, options.workers, options.snapshot)


if __name__ == "__main__":
    main()
