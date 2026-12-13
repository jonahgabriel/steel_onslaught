"""Build a portable replay viewer from a finished search case or a study index."""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Any

from ruleset import SearchRuleset

type Json = dict[str, Any]
ASSETS = (
    "search.html",
    "play.html",
    "search.css",
    "search-board.js",
    "search.js",
    "search-human.js",
)
SEATS = ("red", "blue")


def write_json(path: Path, value: Json) -> None:
    path.write_text(json.dumps(value, separators=(",", ":")) + "\n", encoding="utf-8")


def project(case: Json, out: Path, trial: Json) -> Json:
    if case.get("version") != "search-arena-case.v1":
        raise ValueError("Expected a completed search-arena-case.v1 record")
    result = case["result"]
    if "ruleset" in result:
        contract = SearchRuleset.model_validate(result["ruleset"])
        if contract.fingerprint() != result.get("rulesetSha256"):
            raise ValueError("Replay ruleset fingerprint mismatch.")
    match_id = result["id"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", match_id):
        raise ValueError("Invalid match identifier")
    rounds = result["rounds"]
    if not rounds or not result["winner"] or (trial and trial["id"] != match_id):
        raise ValueError("A replay needs a completed match matching its index")
    # The interactive board needs exact contact receipts, but not repeated route menus.
    compact = {"version": "search-arena-view.v1", "result": result}
    for key in ("views", "sensorViews"):
        views = case[key]
        compact[key] = {}
        for seat in SEATS:
            if [v["round"] for v in views[seat]] != [r["number"] for r in rounds]:
                raise ValueError(f"Missing opening observations for {match_id} {seat}")
            compact[key][seat] = [
                {k: frame[k] for k in ("round", "sight", "seat", "scores", "own", "contacts")}
                for frame in views[seat]
            ]
    relative = f"records/{match_id}.json"
    (out / "records").mkdir(parents=True, exist_ok=True)
    write_json(out / relative, compact)
    size = result["board"]["size"]
    sight = result["sight"]
    variant = "full sight" if sight is None else f"sight {sight}"
    pilots = list(dict.fromkeys(result["pilots"].values()))
    participants = " vs ".join(pilots) if len(pilots) > 1 else f"{pilots[0]} mirror"
    if trial:
        participants = f"Foundry {trial['foundrySeat']} · game {trial['repeat']}"
    label = f"{size} x {size} · {variant} · {result['board']['roundLimit']} rounds"
    return {
        "id": match_id,
        "file": relative,
        "size": size,
        "sight": sight,
        "variant": result["variant"],
        "roundLimit": result["board"]["roundLimit"],
        "label": f"{label} · {participants}",
    }


def install(out: Path, games: list[Json], play_url: str | None, *, study: bool, kit: bool) -> None:
    for asset in ASSETS:
        shutil.copyfile(Path(__file__).with_name(asset), out / asset)
    shutil.copyfile(out / "search.html", out / "index.html")
    default = next((g["id"] for g in games if g["sight"] is not None), games[0]["id"])
    write_json(
        out / "search-index.json",
        {
            "version": 1,
            "games": games,
            "featured": default,
            "playUrl": play_url,
            "study": study,
            "kit": kit,
        },
    )


def build_case(case: Json, out: Path, *, play_url: str | None = "./play.html") -> None:
    game = project(case, out, {})
    install(out, [game], play_url, study=False, kit=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--case", type=Path)
    sources.add_argument("--study", type=Path)
    parser.add_argument("--extra-study", type=Path, action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--play-url")
    parser.add_argument("--has-study", action="store_true")
    parser.add_argument("--has-kit", action="store_true")
    args = parser.parse_args()
    if args.case:
        if args.extra_study:
            parser.error("--extra-study requires --study")
        games = [project(json.loads(args.case.read_text()), args.out, {})]
    else:
        games = []
        seen = set()
        for directory in [args.study, *args.extra_study]:
            study = directory.resolve()
            for trial in json.loads((study / "index.json").read_text())["games"]:
                if trial["id"] in seen:
                    raise ValueError("Duplicate match identifier in the replay library")
                seen.add(trial["id"])
                source = (study / trial["record"]).resolve()
                if not source.is_relative_to(study):
                    raise ValueError("Study records must reside inside the supplied study")
                games.append(project(json.loads(source.read_text()), args.out, trial))
        if not games:
            parser.error("The study contains no completed games")
    install(args.out, games, args.play_url, study=args.has_study, kit=args.has_kit)


if __name__ == "__main__":
    main()
