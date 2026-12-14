"""Paired scripted playtests for terrain selection. No model service or network."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import arena
import cover
import draft
import human
import matches
import presentation
import trial


def frame(state, turn, paths, events):
    return dict(
        t=turn,
        tanks={k: [*u.position, u.hull] for k, u in state.tanks.items()},
        scores=dict(state.scores),
        paths=paths,
        shots=[[e["tank_id"], e["target"], e["amount"]] for e in events if e["kind"] == "shot"],
        contested=any(e["kind"] == "contested" for e in events),
    )


def play(layout, seed, kit):
    """Both sides receive the same kit. The policy gets only its own view and menu."""
    draw = draft.spec(seed, True, layout["style"], layout["seed"])
    kits = dict.fromkeys(draft.SIDES, kit)
    board, state = arena.opening(draw, kits)
    initial = state
    previous = None
    rounds = []
    while state.winner is None:
        prepared = arena.prepare(state, draw, kits, previous)
        _, views, menus = prepared
        answers = {s: human.scripted(state, draw, s, views[s], menus[s]) for s in draft.SIDES}
        state, previous = arena.advance(state, draw, kits, prepared, answers)
        rounds.append(previous)
    return summarize(layout, seed, kit, board, initial, rounds)


def summarize(layout, seed, kit, board, initial, rounds):
    frames = [frame(initial, 0, {}, [])]
    opening = sum(len(v["visible"]) for v in rounds[0]["views"].values())
    contacts = []
    hits = []
    quiet = score_turns = contested = 0
    for previous in rounds:
        state = arena.rules.State.model_validate(previous["after"])
        if any(v["visible"] for v in previous["views"].values()):
            contacts.append(previous["turn"])
        f = frame(state, previous["turn"], previous["paths"], previous["events"])
        hit = any(shot[2] for shot in f["shots"])
        if hit:
            hits.append(f["t"])
        scored = f["scores"] != frames[-1]["scores"]
        score_turns += scored
        contested += f["contested"]
        quiet += not (hit or scored or f["contested"])
        frames.append(f)
    summary = dict(
        turns=len(frames) - 1,
        openingSight=opening,
        firstContact=contacts[0] if contacts else None,
        firstHit=hits[0] if hits else None,
        contested=contested,
        scoreTurns=score_turns,
        quiet=quiet,
        winner=state.winner,
        reason=state.reason,
    )
    game = dict(map=layout["id"], seed=seed, kit=kit, summary=summary, frames=frames)
    return {k: board[k] for k in ("size", "west", "east", "walls")}, game


def measure(args):
    layout, seeds = args
    games = []
    for seed in seeds:
        for kit in ("Radar", "Plating"):
            board, game = play(layout, seed, kit)
            games.append(game)
    return dict(layout, board=board), games


def screen(map_seeds, seeds, workers=1, play_url=None):
    if (
        not map_seeds
        or not seeds
        or len(set(map_seeds)) != len(map_seeds)
        or len(set(seeds)) != len(seeds)
    ):
        raise ValueError("Supply distinct map and roster seeds within each list")
    layouts = [dict(id="classic", style="classic", seed=0)]
    layouts.extend(
        dict(id=f"{s}-{n}", style=s, seed=n) for s in cover.STYLES[1:] for n in map_seeds
    )
    work = [(layout, seeds) for layout in layouts]
    if workers == 1:
        rows = [measure(pair) for pair in work]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(measure, work))
    return compare(rows, play_url, "scripted")


def from_runs(dirs, seed, play_url=None):
    """Rebuild both branches from native evidence. Never dispatch fresh orders."""
    rows = []
    reference = {}
    seen = {"runId": set(), "correlationId": set()}
    for i, directory in enumerate(dirs):
        admission = trial.prepare(directory, None, False)
        condition = admission.condition if admission else None
        if i == 0:
            baseline_memory = condition
        elif baseline_memory != condition:
            raise ValueError("Terrain comparisons require identical starting memory")
        if seed not in draft.CFG["matchSeeds"]:
            raise ValueError("Roster must be present in both runs")
        style = draft.CFG.get("terrain", "classic")
        n = draft.CFG.get("mapSeed", 0)
        if (style == "classic") != (i == 0):
            raise ValueError("Supply a classic run followed by a terrain run")
        layout = dict(id=f"{style}-{n}" if i else "classic", style=style, seed=n)
        draws = [draft.league_draw(seed, veil) for veil in (True, False)]
        report = matches.run(draws, False, 1, request=admission)
        # Shop choices may be held fixed, but every team lock needs its own decision.
        for receipt in report["receipts"]:
            if receipt["stage"].startswith("round-"):
                for key, used in seen.items():
                    if receipt[key] in used:
                        raise ValueError(f"Reused turn {key} across boards")
                    used.add(receipt[key])
        batch = []
        for g in report["games"]:
            veil = g["draw"]["veil"]
            controls = (
                g["draw"]["teams"],
                g["kits"],
                g["initial"]["tanks"],
                g["board"]["west"],
                g["board"]["east"],
            )
            if i and controls != reference[veil]:
                raise ValueError("Rosters, kits, deployments and relays must match across boards")
            reference[veil] = controls
            label = (
                ("Cloak" if veil else "Standard")
                + " · "
                + " / ".join(g["kits"][side] for side in draft.SIDES)
            )
            board, game = summarize(
                layout,
                seed,
                label,
                g["board"],
                arena.rules.State.model_validate(g["initial"]),
                g["rounds"],
            )
            game["veil"] = veil
            batch.append(game)
        rows.append((dict(layout, board=board), batch))
    return compare(rows, play_url, "ONEX")


def compare(rows, play_url, source):
    controls = {(g["seed"], g["kit"]): g["frames"][1]["paths"] for g in rows[0][1]}
    games = [g for _, batch in rows for g in batch]
    for game in games:
        ref = controls[(game["seed"], game["kit"])]
        observed = game["frames"][1]["paths"]
        game["summary"]["routeChanges"] = sum(ref[k] != observed[k] for k in ref)
    return dict(maps=[layout for layout, _ in rows], games=games, playUrl=play_url, source=source)


def render(data):
    template = presentation.client(Path(__file__).with_name("maps.in"))
    if template.count("/*REPORT*/") != 1:
        raise ValueError("Missing report marker")
    return template.replace(
        "/*REPORT*/", json.dumps(data, separators=(",", ":")).replace("<", r"\u003c")
    )


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--map-seed", action="append", type=int)
    args.add_argument("--seed", action="append", type=int)
    args.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args.add_argument("--play-port", type=int)
    args.add_argument("--from-runs", nargs=2, type=Path, metavar=("CLASSIC", "VARIANT"))
    opts = args.parse_args()
    if opts.play_port is not None and not 1 <= opts.play_port <= 65535:
        args.error("Invalid local game port")
    link = f"http://127.0.0.1:{opts.play_port}/" if opts.play_port else None
    if opts.from_runs:
        if not opts.seed or len(opts.seed) != 1 or opts.map_seed:
            args.error("Comparing recorded runs requires exactly one roster seed and no map seed")
        data = from_runs(opts.from_runs, opts.seed[0], link)
    else:
        data = screen(
            opts.map_seed or list(range(11, 23)),
            opts.seed or draft.CFG["seeds"],
            opts.workers,
            link,
        )
    opts.out.mkdir(parents=True, exist_ok=True)
    (opts.out / "survey.json").write_text(json.dumps(data, separators=(",", ":")))
    (opts.out / "index.html").write_text(render(data))
    print(len(data["maps"]), "boards,", len(data["games"]), data["source"], "matches")
    print((opts.out / "index.html").resolve().as_uri())


if __name__ == "__main__":
    main()
