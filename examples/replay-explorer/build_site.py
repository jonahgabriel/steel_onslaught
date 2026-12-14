"""Build a static replay explorer from completed squad-lab case files."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from build_traces import Json, compact, export
from rematch import export_rematches

from steel_onslaught.v2.transfer_runner import run_lab

HERE = Path(__file__).resolve().parent
GAME_WEB = HERE.parents[1] / "src" / "steel_onslaught" / "v2" / "web"


def add_case(path: Path, site: Path) -> Json:
    raw = path.read_bytes()
    wrapper = json.loads(raw)
    if wrapper.get("version") != "squad-lab-case.v1":
        raise ValueError(f"{path.name} is not a completed squad-lab case")
    key = wrapper["case_id"]
    identity = [wrapper[k] for k in ("experiment_id", "arm", "receiver_seat", "repeat", "inputs")]
    if key != hashlib.sha256(compact(identity)).hexdigest():
        raise ValueError(f"Case identity does not match its recorded inputs in {path.name}")
    record = f"records/{key}.json"
    with (site / record).open("xb") as f:
        f.write(raw)
    result = wrapper["result"]
    if not result["rounds"]:
        raise ValueError(f"{path.name} has no recorded rounds")
    return {
        "id": key,
        "experimentId": wrapper["experiment_id"],
        "caseId": key,
        "record": record,
        "recordSha256": hashlib.sha256(raw).hexdigest(),
        "resultSha256": wrapper["result_sha256"],
        "red": result["pilots"]["red"],
        "blue": result["pilots"]["blue"],
        "rounds": len(result["rounds"]),
        "winner": result["winner"],
        "reason": result["reason"],
        "relay": result["rounds"][-1]["state"]["scores"],
        "flowRound": next(
            (
                r["number"]
                for r in result["rounds"]
                if any(e["kind"] == "score" for e in r["events"])
            ),
            1,
        ),
    }


def index_html(games: list[Json], *, rematches: bool) -> str:
    items = []
    for game in games:
        case_id = game["caseId"]
        pilots = escape(f"{game['red']} vs {game['blue']}")
        outcome = escape(f"{game['winner']} · {game['reason'].replace('_', ' ')}")
        items.append(
            f'<li><p><a href="replay.html?game={case_id}">{pilots}</a></p>'
            f"<p>{escape(game['experimentId'])} · {case_id[:8]} · "
            f"{game['rounds']} rounds · {outcome}</p>"
            f'<a href="replay.html?game={case_id}&amp;view=flow&amp;round={game["flowRound"]}">'
            f"Event flow · Round {game['flowRound']}</a></li>"
        )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="stylesheet" href="replay.css"><title>Squad replays</title>'
        "</head><body><main><h1>Squad replays</h1>"
        + ('<p><a href="rematch.html">Compare rematches</a></p>' if rematches else "")
        + "<ol>"
        + "".join(items)
        + "</ol></main></body></html>"
    )


def build(
    cases: list[Path],
    demo: bool,
    output: Path,
    *,
    rematch_manifest: Path | None = None,
    rematch_demo: bool = False,
) -> None:
    output = output.absolute()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("Choose a new or empty output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        work = Path(scratch)
        if demo or rematch_demo:
            run = work / "run"
            scenarios = [HERE / "demo.yaml"]
            if rematch_demo:
                scenarios.append(HERE / "rematch-demo.yaml")
            report = run_lab(scenarios, run)
            if not report["complete"]:
                raise ValueError("Scripted demo could not finish")
            cases = [run / row["file"] for row in report["cases"]]
        site = work / "site"
        (site / "records").mkdir(parents=True)
        games = [add_case(case, site) for case in cases]
        (site / "season.json").write_text(json.dumps({"title": "Squad replays", "games": games}))
        export(site, site / "traces")
        if rematch_demo:
            fixtures = {game["experimentId"]: game["id"] for game in games}
            matches = [
                {"game": fixtures["replay-demo"], "season": "Demo 1", "red": "rook", "blue": "ivy"},
                {
                    "game": fixtures["rematch-demo"],
                    "season": "Demo 2",
                    "red": "ivy",
                    "blue": "rook",
                },
            ]
            rematch_manifest = work / "competitors.json"
            rematch_manifest.write_text(json.dumps({"version": 1, "matches": matches}))
        if rematch_manifest is not None:
            export_rematches(site, rematch_manifest)
            for name in ("rematch.html", "rematch.css", "rematch.js"):
                shutil.copyfile(HERE / name, site / name)
        for name in ("squad-flow.js", "squad-flow.css"):
            shutil.copyfile(GAME_WEB / name, site / name)
        for asset in HERE.glob("replay*"):
            if asset.suffix in {".html", ".css", ".js"}:
                shutil.copyfile(asset, site / asset.name)
        (site / "index.html").write_text(
            index_html(games, rematches=rematch_manifest is not None), encoding="utf-8"
        )
        site.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="play two deterministic scripted pilots")
    mode.add_argument(
        "--rematch-demo", action="store_true", help="play two scripted meetings across demo seasons"
    )
    mode.add_argument("--case", type=Path, action="append", help="completed case JSON, repeatable")
    parser.add_argument("--output", required=True, type=Path, help="new or empty site directory")
    parser.add_argument(
        "--rematch-manifest", type=Path, help="season and competitor identities for imported cases"
    )
    args = parser.parse_args()
    if args.rematch_manifest and not args.case:
        parser.error("--rematch-manifest requires --case")
    try:
        build(
            args.case or [],
            args.demo,
            args.output,
            rematch_manifest=args.rematch_manifest,
            rematch_demo=args.rematch_demo,
        )
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.exit(1, f"Could not build replay site: {exc}\n")
    print(f"Replay site ready at {args.output}")


if __name__ == "__main__":
    main()
