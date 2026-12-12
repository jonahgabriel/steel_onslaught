"""Run guild trials through the installed operator CLI using user-owned YAML overlays."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from steel_onslaught.v2 import squad_rules as rules


def write_overlay(path: Path, guild: str, tier: int) -> None:
    path.write_text(f"version: squad-guild.v1\nguild: {guild}\ntier: {tier}\n", encoding="utf-8")


def verify_rounds(trial: dict[str, Any]) -> None:
    assert trial["gridSize"] == 40 and trial["pilots"] == {"red": "scripted", "blue": "scripted"}
    assert trial["guilds"] == {
        side: {"version": "squad-guild.v1", "guild": guild, "tier": 2}
        for side, guild in (("red", "courier"), ("blue", "foundry"))
    }
    stats = trial["effectiveStats"]
    assert stats["red-1"] == {"max_steps": 6, "max_hull": 4, "attack_cost": 3}
    assert stats["blue-2"] == {"max_steps": 4, "max_hull": 4, "attack_cost": 1}
    state = rules.State.model_validate(trial["initial"])
    assert state.tanks["red-1"].hull == state.tanks["blue-2"].hull == 4
    counts = {"attacks": 0, "long marches": 0}
    for record in trial["rounds"]:
        assert record["state"]["guilds"] == trial["guilds"]
        orders = {k: rules.Order.model_validate(v) for k, v in record["orders"].items()}
        resolved = rules.resolve_round(state, orders)
        assert resolved.model_dump(mode="json") == record
        for tank, next_unit in record["state"]["tanks"].items():
            path = record["paths"].get(tank, [])
            shot = tank in orders and orders[tank].action == "Attack"
            charge = len(path) + (stats[tank]["attack_cost"] if shot else 0)
            regain = 3 if next_unit["hull"] and resolved.state.winner is None else 0
            assert next_unit["pressure"] == min(6, state.tanks[tank].pressure - charge + regain)
            counts["attacks"] += int(tank == "blue-2" and shot)
            counts["long marches"] += int(tank == "red-1" and len(path) > 4)
        state = resolved.state
    assert state.winner == trial["winner"] and state.winner is not None
    assert counts["attacks"] > 0 and counts["long marches"] > 0, counts
    print(
        f"Round-by-round pressure and hull verified for {len(trial['rounds'])} rounds. "
        f"Foundry shots {counts['attacks']}, extended Courier routes {counts['long marches']}."
    )


def main() -> None:
    executable, output = map(Path, sys.argv[1:])
    with TemporaryDirectory() as temporary:
        work = Path(temporary)
        probe = work / "codex"
        probe.write_text('#!/bin/sh\n: > "$0.called"\nexit 78\n', encoding="utf-8")
        probe.chmod(0o700)
        environment = {**os.environ, "PATH": str(work) + os.pathsep + os.defpath}
        red, blue = work / "courier.yaml", work / "foundry.yaml"
        write_overlay(red, "courier", 2)
        write_overlay(blue, "foundry", 2)
        command = [str(executable), "squad-guild-trial"]
        configured = [
            *command,
            "--grid-size",
            "40",
            "--red-overlay",
            str(red),
            "--blue-overlay",
            str(blue),
        ]
        subprocess.run(
            [*configured, "--output", str(output)], cwd=work, env=environment, check=True
        )
        verify_rounds(json.loads(output.read_bytes()))
        neutral = work / "neutral.json"
        subprocess.run([*command, "--output", str(neutral)], cwd=work, env=environment, check=True)
        rounds = json.loads(neutral.read_bytes())["rounds"]
        digest = hashlib.sha256(
            json.dumps(rounds, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        assert digest == "0e3e500fba15c6bdd5e0771b6da0ca51626e6f532ae612643a07c00e8bd61418"
        write_overlay(blue, "foundry", 99)
        rejected = subprocess.run(
            [*configured, "--pilot", "luna", "--output", str(work / "invalid.json")],
            cwd=work,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert rejected.returncode and "tier" in (rejected.stdout + rejected.stderr).lower(), (
            rejected
        )
        assert not probe.with_suffix(".called").exists()
        print(f"Neutral hash {digest}. Invalid guild tier rejected with no pilot launch.")


if __name__ == "__main__":
    main()
