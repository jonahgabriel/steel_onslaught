"""Build the public theatre from the three reviewed recordings, without a model provider."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from build_traces import Json, build_trace, compact, require

from steel_onslaught.v2.transfer_contract import load_manifest
from steel_onslaught.v2.transfer_match import run_transfer_case

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WEB = ROOT / "src" / "steel_onslaught" / "v2" / "web"

# Pin the full public projections, including nested orders and events. Re-review the
# recording before changing a pin. The Luna digest matches test_squad_grid_api.py.
RECORDINGS = {
    "luna": "a2f7f7475672d199ced6f3cddbb704621b61d627b74f1ec8531a727cd056734e",
    "opening": "091117e971d8aea06bb44780a104ff68dbe84168fa516711fb06e92bb360803d",
    "rematch": "22007ae69774b715d3e2edddf1a100246c7645b3900f35b42cbc829143415217",
}
ASSETS = (
    "theatre.css",
    "theatre.js",
    "theatre-board.js",
    "replay.html",
    "replay.css",
    "replay.js",
    "replay-events.css",
    "replay-events.js",
    "replay-trace.css",
    "replay-trace.js",
    "replay-charts.css",
    "replay-charts.js",
    "replay-focus.js",
)


def recording(key: str) -> Json:
    if key == "luna":
        result = json.loads((WEB / "freight-exchange-luna-control.json").read_bytes())
    else:
        demo = {"opening": "demo.yaml", "rematch": "rematch-demo.yaml"}[key]
        scenario = load_manifest(HERE / demo)
        require(
            scenario.receiver.kind == scenario.opponent.kind == "scripted",
            "Public demos require two scripted pilots",
        )
        (arm,) = scenario.arms
        result = run_transfer_case(
            scenario.id, scenario, arm, "red", 1, requester_factory=lambda _: None
        )
    public = {k: result[k] for k in ("board", "initial", "rounds", "winner", "reason")}
    require(
        hashlib.sha256(compact(public)).hexdigest() == RECORDINGS[key],
        f"Unexpected public recording for {key}",
    )
    return public


def write_match(site: Path, key: str) -> Json:
    result = recording(key)
    pilot = "Luna" if key == "luna" else "Scripted"
    digest = RECORDINGS[key]
    wrapper = {
        "experiment_id": key,
        "case_id": digest,
        "result_sha256": digest,
        "result": result,
    }
    # Recompute from orders, checking the board, each resolved round and the verdict.
    trace = build_trace(wrapper, key, public_pilot=pilot)
    record_file = f"records/{key}.json"
    trace_file = f"traces/{key}.json"
    raw = compact(wrapper) + b"\n"
    (site / record_file).write_bytes(raw)
    (site / trace_file).write_bytes(compact(trace) + b"\n")
    rounds = result["rounds"]
    return {
        "id": key,
        "red": pilot,
        "blue": pilot,
        "record": record_file,
        "trace": trace_file,
        "caseId": digest,
        "experimentId": key,
        "recordSha256": hashlib.sha256(raw).hexdigest(),
        "resultSha256": digest,
        "rounds": len(rounds),
        "winner": result["winner"],
        "reason": result["reason"],
        "relay": rounds[-1]["state"]["scores"],
        "size": result["board"]["size"],
        "events": sum(len(row["events"]) for row in rounds),
        "orders": sum(len(row["orders"]) for row in rounds),
    }


def build(output: Path) -> None:
    output = output.absolute()
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("Choose a new or empty output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        site = Path(scratch) / "site"
        (site / "records").mkdir(parents=True)
        (site / "traces").mkdir()
        games = [write_match(site, key) for key in RECORDINGS]
        (site / "season.json").write_bytes(compact({"title": "Steel Onslaught", "games": games}))
        for asset in ASSETS:
            shutil.copyfile(HERE / asset, site / asset)
        for asset in ("squad-flow.js", "squad-flow.css"):
            shutil.copyfile(WEB / asset, site / asset)
        shutil.copyfile(HERE / "theatre.html", site / "index.html")
        banner = ROOT / "docs" / "media" / "steel-onslaught.jpg"
        shutil.copyfile(banner, site / banner.name)
        (site / ".nojekyll").touch()
        site.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new or empty site directory")
    args = parser.parse_args()
    try:
        build(args.output)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"Could not build public replays: {exc}\n")
    print(f"Public replays ready at {args.output}")
