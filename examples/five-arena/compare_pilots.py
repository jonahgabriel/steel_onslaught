"""Replay paired 5v5 scripted self-play on two disjoint roster batches, offline."""

import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
from statistics import mean

import arena
import draft
import human

POLICIES = tuple(human.PILOTS)
BATCHES = {"training": range(1, 25), "holdout": range(101, 125)}
TERRAINS = ("classic", "scatter", "screens", "pockets")


def allied_stops(events):
    """Count units halted with an ally in the same cell on the same movement step."""
    groups = Counter(
        (arena.rules.team_of(e["tank_id"]), e["step"], tuple(e["cell"]))
        for e in events
        if e["kind"] == "stop" and e["reason"] == "same_destination"
    )
    return sum(n for n in groups.values() if n > 1)


def play(job):
    batch, seed, terrain, policy = job
    map_seed = 0 if terrain == "classic" else seed + 1000
    draw = draft.spec(seed, True, terrain, map_seed)
    kits = {s: draw["teams"][s]["kits"][0] for s in draft.SIDES}
    _, state = arena.opening(draw, kits)
    previous = None
    contests = stops = shared = 0
    while state.winner is None:
        prepared = arena.prepare(state, draw, kits, previous)
        _, views, menus = prepared
        orders = {
            s: human.scripted(state, draw, s, views[s], menus[s], policy=policy)
            for s in draft.SIDES
        }
        state, previous = arena.advance(state, draw, kits, prepared, orders)
        events = previous["events"]
        contests += sum(e["kind"] == "contested" for e in events)
        stops += sum(e["kind"] == "stop" for e in events)
        shared += allied_stops(events)
    return dict(
        batch=batch,
        seed=seed,
        terrain=terrain,
        mapSeed=map_seed,
        veil=True,
        kits=kits,
        policy=policy,
        turns=previous["turn"],
        score=dict(state.scores),
        winner=state.winner,
        reason=state.reason,
        contests=contests,
        stops=stops,
        alliedStops=shared,
    )


def summarize(batch, policy, games):
    rows = [g for g in games if g["batch"] == batch and g["policy"] == policy]
    return dict(
        batch=batch,
        policy=policy,
        games=len(rows),
        points=sum(sum(g["score"].values()) for g in rows),
        scoreless=sum(not any(g["score"].values()) for g in rows),
        contestedGames=sum(g["contests"] > 0 for g in rows),
        contests=sum(g["contests"] for g in rows),
        bothScored=sum(all(g["score"].values()) for g in rows),
        stops=sum(g["stops"] for g in rows),
        alliedStops=sum(g["alliedStops"] for g in rows),
        draws=sum(g["winner"] == "draw" for g in rows),
        atLimit=sum(g["reason"].startswith("round_limit_") for g in rows),
        eliminations=sum(
            g["reason"].startswith(("elimination", "mutual_destruction")) for g in rows
        ),
        meanTurns=round(mean(g["turns"] for g in rows), 2),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--json", type=Path, help="Write summaries and per-game data to this file")
    args = parser.parse_args()
    jobs = [
        (batch, seed, terrain, policy)
        for batch, seeds in BATCHES.items()
        for seed, terrain, policy in product(seeds, TERRAINS, POLICIES)
    ]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        games = list(pool.map(play, jobs))
    summary = [summarize(b, p, games) for b, p in product(BATCHES, POLICIES)]
    print(*summary[0], sep="\t")
    for row in summary:
        print(*row.values(), sep="\t")
    if args.json:
        args.json.write_text(json.dumps(dict(summary=summary, games=games), indent=2) + "\n")


if __name__ == "__main__":
    main()
