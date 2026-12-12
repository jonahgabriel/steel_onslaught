"""Run the documented transfer-lab workflow outside the checkout against an installed CLI."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def read(path):
    return json.loads(path.read_bytes())


def check(cli, examples, root):
    inputs = root / "examples"
    shutil.copytree(examples, inputs)
    marker = root / "unexpected-codex-call"
    codex = root / "codex"
    codex.write_text('#!/bin/sh\ntouch "$STEEL_PROOF_CALL_MARKER"\nexit 1\n')
    codex.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{root}:{os.environ['PATH']}",
        "STEEL_PROOF_CALL_MARKER": str(marker),
    }

    def run(*args):
        subprocess.run([cli, "squad-lab", *args], cwd=root, env=env, check=True, timeout=180)

    def study(manifest, output, jobs):
        run("run", manifest, "--output-dir", output, "--jobs", str(jobs))
        return read(output / "report.json")

    teacher = root / "teacher"
    [submitted] = study(inputs / "teachers" / "scripted.yaml", teacher, 1)["cases"]
    assert submitted["status"] == "complete"
    generated = root / "fresh-corpus.json"
    run(
        "corpus",
        "--source",
        teacher / submitted["file"],
        "--seat",
        "red",
        "--group-id",
        "scripted-practice-24",
        "--output",
        generated,
    )
    [source] = read(generated)["sources"]
    [bundled] = read(inputs / "corpora" / "scripted-practice.json")["sources"]
    assert source["case_id"] == submitted["case_id"]
    for key in (
        "group_id",
        "seat",
        "initial",
        "pilot",
        "rules_version",
        "orders",
        "replay_sha256",
        "winner",
        "reason",
    ):
        assert source[key] == bundled[key], key
    assert source["initial"]["size"] == 24 and source["seat"] == "red" and source["orders"]
    print(
        f"Rebuilt 24x24 Red teacher corpus against {len(source['orders'])} rounds."
        f" Replay {source['replay_sha256']}."
    )

    serial, parallel = root / "serial", root / "parallel"
    offline = inputs / "offline"
    report = study(offline, serial, 1)
    assert report == study(offline, parallel, 16) and report["complete"]
    rows = report["cases"]
    assert len(rows) == len({r["case_id"] for r in rows}) == 8
    assert {r["experiment_id"] for r in rows} == {"standard-history", "guild-briefing"}
    witnesses = {}
    for row in rows:
        assert row["status"] == "complete"
        relative = row["file"]
        artifact = serial / relative
        assert artifact.read_bytes() == (parallel / relative).read_bytes()
        witnesses[relative] = artifact.stat().st_mtime_ns
        result = read(artifact)["result"]
        assert result["winner"] in {"draw", "red", "blue"} and result["rounds"]
        assert all(seat["modelPromptCalls"] == 0 for seat in result["seats"].values())
        context = result["context"]
        assert len(context["text"].encode()) == context["bytes"] <= 4096
        assert (context["bytes"] > 0) == (row["arm"] == "briefed")

    analysis = read(serial / "analysis.json")
    assert analysis == read(parallel / "analysis.json") and analysis["expected"] == 8
    assert len(analysis["strata"]) == 2
    for stratum in analysis["strata"]:
        arms = {a["id"]: a for a in stratum["arms"]}
        paired = arms["briefed"]["versus_control"]
        assert paired["complete_pairs"] == 2 and not paired["unpaired"]
        assert {r["seat"] for r in paired["pairs"]} == {"red", "blue"}
        assert all(arm["context"]["games_receiving_nonempty_context"] == 0 for arm in arms.values())
        assert paired["mean_treatment_minus_control"]["result_points"] == 0
    print("Eight matches and four within-seat pairs gave identical outputs at jobs 1 and 16.")

    broken = rows[0]["file"]
    original = (serial / broken).read_bytes()
    truncated = b"truncated transfer-lab proof case"
    (serial / broken).write_bytes(truncated)
    assert study(offline, serial, 16) == report
    assert (serial / broken).read_bytes() == original
    assert all(
        (serial / name).stat().st_mtime_ns == stamp
        for name, stamp in witnesses.items()
        if name != broken
    )
    assert [f.read_bytes() for f in (serial / "invalid").glob("*.json")] == [truncated]
    assert not marker.exists()
    print("Resume repaired one case and preserved seven. Scripted pilots made zero model calls.")


if __name__ == "__main__":
    with TemporaryDirectory() as temporary:
        check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(temporary))
