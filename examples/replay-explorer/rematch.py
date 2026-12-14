"""Project verified replay-site fixtures under operator-supplied competitor identities."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from build_traces import Json, compact, require

SEATS = ("red", "blue")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
SHA256 = re.compile(r"[0-9a-f]{64}")
EMPTY_SHA = hashlib.sha256(b"").hexdigest()


def digest(value: Any) -> str:
    return hashlib.sha256(compact(value)).hexdigest()


def other(seat: str) -> str:
    return "blue" if seat == "red" else "red"


def cell(point: list[int], size: int, rotated: bool) -> list[int]:
    if len(point) != 2 or any(type(v) is not int or not 0 <= v < size for v in point):
        raise ValueError("Invalid board coordinate")
    return [size - 1 - v for v in point] if rotated else point


def slot(tank: str) -> int:
    match = re.fullmatch(r"(?:red|blue)-([12])", tank)
    if not match:
        raise ValueError(f"Unexpected tank slot: {tank!r}")
    return int(match[1])


def world_key(state: Json, side: str, size: int, rotated: bool) -> str:
    """A round's board before orders, expressed in the entrant's facing and slots."""
    squad_states = []
    for team in (side, other(side)):
        tanks = []
        for n in (1, 2):
            tank = state["tanks"][f"{team}-{n}"]
            tanks.append({**tank, "position": cell(tank["position"], size, rotated)})
        squad_states.append([state["scores"][team], state.get("guilds", {}).get(team), tanks])
    return digest(squad_states)


def terrain_key(board: Json, side: str, rotated: bool) -> str:
    fields = ("walls", board["enemyRelays"][other(side)], board["enemyRelays"][side])
    return digest(
        [
            board["size"],
            [sorted(cell(p, board["size"], rotated) for p in board[field]) for field in fields],
        ]
    )


def source_ids(values: Any) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(s, str) and s for s in values):
        raise ValueError("Invalid archive source identifiers")
    if len(values) != len(set(values)):
        raise ValueError("Duplicate archive source identifier")
    return values


def return_scouting(study: Json, side: str, count: int, trace: Json) -> Json:
    require(study.get("version") == "return-scouting.v1", "Unsupported return scouting version")
    eligible = source_ids(study["eligible"])
    seat = study["seats"][side]
    selected = source_ids(seat["selected"])
    require(set(selected) <= set(eligible), "A selected archive was outside the offered pool")
    require(bool(SHA256.fullmatch(seat["selectionPromptSha256"])), "Invalid offer prompt digest")
    deliveries = seat["deliveries"]
    require(len(deliveries) == count, "Incomplete return scouting receipts")
    for n, row in enumerate(deliveries, 1):
        require(
            row["round"] == n
            and source_ids(row["sourceIds"]) == selected
            and bool(SHA256.fullmatch(row["promptSha256"]))
            and bool(SHA256.fullmatch(row["archiveSha256"]))
            and type(row["archiveBytes"]) is int
            and row["archiveBytes"] >= 0
            and (row["archiveBytes"] > 0) == bool(selected)
            and (row["archiveSha256"] != EMPTY_SHA) == bool(selected)
            and (row["archiveBytes"], row["archiveSha256"])
            == (deliveries[0]["archiveBytes"], deliveries[0]["archiveSha256"]),
            "Invalid delivered archive receipt",
        )
    entry: Json = {
        "configuration": None,
        "history": None,
        "sourceIds": selected,
        "eligibleIds": eligible,
        "summary": f"Reported selection: {len(selected)} of {len(eligible)} earlier replays. "
        "Captured planning prompts are unavailable in this trace.",
    }
    node_ids = {node["id"] for node in trace.get("nodes", [])}
    choice, delivery = f"archive:choice:{side}", f"archive:delivery:{side}"
    if (
        trace.get("archiveEvidenceVersion") == "head-to-head-receipts.v1"
        and {choice, delivery} <= node_ids
    ):
        entry.update(
            choiceNode=choice,
            deliveryNode=delivery,
            history=bool(selected),
            summary=(
                f"Selected {len(selected)} of {len(eligible)} available replays. "
                f"Archive verified in all {count} planning prompts."
                if selected
                else f"Declined earlier replays. All {count} planning prompts omitted the archive."
            ),
        )
    return entry


def scouting(case: Json, side: str, trace: Json) -> Json:
    seat = case["seats"][side]
    count = len(case["rounds"])
    if "rematchScouting" in case:
        return return_scouting(case["rematchScouting"], side, count, trace)
    if "scouting" in case:
        study = case["scouting"]
        is_receiver = side == case["briefing"]["seat"]
        history = bool(study["opponentHistory"]) and is_receiver
        configuration = bool(study["opponentConfiguration"]) if is_receiver else None
        nodes = {n["id"]: n for n in trace.get("nodes", [])}
        views = [nodes.get(f"r{i}:view:{side}", {}).get("detail", {}) for i in range(1, count + 1)]
        verified = all(
            view.get("opponentHistoryVisible") is history
            and isinstance(view.get("opponentConfigurationVisible"), bool)
            and isinstance(view.get("promptSha256"), str)
            and bool(SHA256.fullmatch(view["promptSha256"]))
            for view in views
        )
        if not verified:
            return {
                "configuration": None,
                "history": None,
                "sourceIds": [],
                "summary": "Scouting policy recorded. Per-turn scouting inputs are unavailable.",
            }
        source_list: list[str] = []
        config = views[0]["opponentConfigurationVisible"]
        require(
            all(view["opponentConfigurationVisible"] == config for view in views),
            "Configuration visibility varied across this scouting case",
        )
        require(not is_receiver or configuration == config, "Scouting configuration mismatch")
        configuration = config
        if history:
            source_list = source_ids(
                [source["caseId"] for source in nodes["study-history"]["detail"]["sources"]]
            )
        equipment = "included enemy equipment" if configuration else "omitted enemy equipment"
        archives = "included opponent history" if history else "omitted opponent history"
        return {
            "configuration": configuration,
            "history": history,
            "sourceIds": source_list,
            "summary": f"Captured prompts {equipment} and {archives}.",
        }
    if seat["kind"] == "scripted":
        return {
            "configuration": None,
            "history": None,
            "sourceIds": [],
            "summary": "Scripted pilot. No model planning requests.",
        }
    receipts = seat["planningReceipts"]
    require(len(receipts) == count, "Incomplete pilot planning receipts")
    sizes = {r["contextBytes"] for r in receipts}
    require(len(sizes) == 1, "Prior replay context length changed across recorded turns")
    size = sizes.pop()
    require(type(size) is int and size >= 0, "Invalid prior context byte count")
    ids = source_ids(case["context"]["source_ids"]) if size else []
    if size:
        require(
            side == case["briefing"]["seat"]
            and size == case["context"]["bytes"]
            and all(r["contextSha256"] == case["context"]["sha256"] for r in receipts),
            "Prior replay context differs from recorded planning receipts",
        )
    return {
        "configuration": None,
        "history": bool(size),
        "sourceIds": ids,
        "summary": (
            f"Planning receipts show {size} bytes of prior-game context."
            if size
            else "Planning receipts show zero bytes of prior-game context."
        ),
    }


def team_projection(case: Json, side: str, identity: str, trace: Json) -> Json:
    board = case["board"]
    size = board["size"]
    rotated = board["enemyRelays"][side] == "west"
    state = case["initial"]
    initial = state
    rounds = []
    for i, turn in enumerate(case["rounds"], 1):
        require(i == turn["number"], "Non-consecutive rounds")
        orders = []
        for tank, order in sorted(turn["orders"].items()):
            if not tank.startswith(side + "-"):
                continue
            start = state["tanks"][tank]["position"]
            path = order["path"]
            target = order["target"]
            target_slot = slot(target) if target is not None else None
            require(
                target is None or target.startswith(other(side) + "-"), "Target is not an enemy"
            )
            signature = [[cell(p, size, rotated) for p in path], order["action"], target_slot]
            orders.append(
                {
                    "slot": slot(tank),
                    "tank": tank,
                    "start": start,
                    "path": path,
                    "action": order["action"],
                    "targetSlot": target_slot,
                    "signature": compact(signature).decode(),
                    "node": f"r{i}:order:{tank}",
                }
            )
        rounds.append(
            {"number": i, "stateKey": world_key(state, side, size, rotated), "orders": orders}
        )
        state = turn["state"]
    return {
        "id": identity,
        "seat": side,
        "model": case["pilots"][side],
        "guild": initial.get("guilds", {}).get(side),
        "loadouts": [initial["tanks"][f"{side}-{n}"]["loadout"] for n in (1, 2)],
        "rotated": rotated,
        "terrainKey": terrain_key(board, side, rotated),
        "scouting": scouting(case, side, trace),
        "rounds": rounds,
    }


def project(site: Path, manifest: Json) -> Json:
    require(
        isinstance(manifest, dict)
        and set(manifest) == {"version", "matches"}
        and type(manifest["version"]) is int
        and manifest["version"] == 1,
        "Expected a version 1 rematch manifest with matches",
    )
    entries = manifest["matches"]
    require(
        isinstance(entries, list) and bool(entries), "A rematch manifest requires match entries"
    )
    season = json.loads((site / "season.json").read_bytes())
    fixtures = {game["id"]: game for game in season["games"]}
    require(len(fixtures) == len(season["games"]), "Duplicate fixture IDs in replay site")
    games = []
    seen_cases: set[str] = set()
    for row in entries:
        require(
            isinstance(row, dict) and set(row) == {"game", "season", "red", "blue"},
            "Each match requires only game, season, red and blue",
        )
        require(
            all(
                isinstance(v, str) and v and v == v.strip() and v.isprintable()
                for v in row.values()
            ),
            "Missing or invalid competitor, season or game identifier",
        )
        key = row["game"]
        require(
            key in fixtures and SAFE_ID.fullmatch(key) is not None,
            f"Unknown or invalid fixture {key!r}",
        )
        require(row["red"] != row["blue"], "A competitor cannot occupy both seats")
        fixture = fixtures[key]
        require(fixture["record"] == f"records/{key}.json", "Unexpected fixture record path")
        raw = (site / fixture["record"]).read_bytes()
        require(
            hashlib.sha256(raw).hexdigest() == fixture["recordSha256"],
            f"Record checksum mismatch: {key}",
        )
        wrapper = json.loads(raw)
        case = wrapper["result"]
        inputs = wrapper["inputs"]
        identity = [
            wrapper[f] for f in ("experiment_id", "arm", "receiver_seat", "repeat", "inputs")
        ]
        case_id = wrapper["case_id"]
        require(
            wrapper["version"] == "squad-lab-case.v1"
            and case_id == digest(identity) == case["id"] == fixture["caseId"],
            f"Invalid case identity: {key}",
        )
        require(case_id not in seen_cases, "Duplicate game or source case in rematch manifest")
        seen_cases.add(case_id)
        require(
            digest(case) == wrapper["result_sha256"] == fixture["resultSha256"],
            f"Result checksum mismatch: {key}",
        )
        count = len(case["rounds"])
        require(
            count > 0
            and (case["winner"], case["reason"], count)
            == (fixture["winner"], fixture["reason"], fixture["rounds"]),
            "Fixture outcome mismatch",
        )
        trace_path = site / "traces" / (key + ".json")
        trace = json.loads(trace_path.read_bytes())
        require(
            (trace["caseId"], trace["fixtureId"], trace["resultSha256"])
            == (case_id, key, fixture["resultSha256"]),
            f"Trace identity mismatch: {key}",
        )
        board = case["board"]
        require(set(board["enemyRelays"].values()) == {"west", "east"}, "Unknown relay orientation")
        teams = {seat: team_projection(case, seat, row[seat], trace) for seat in SEATS}
        for seat in SEATS:
            scouting_record = teams[seat]["scouting"]
            href = f"archive-evidence/{case_id}/{seat}-choice.json"
            if "choiceNode" in scouting_record and (site / href).is_file():
                scouting_record["choiceFile"] = href
        games.append(
            {
                "id": key,
                "caseId": case_id,
                "season": row["season"],
                "board": board,
                "rules": {
                    "version": board["version"],
                    "roundLimit": board["roundLimit"],
                    "scoreTarget": board["scoreTarget"],
                    "rulesSha256": inputs["rules_sha256"],
                },
                "teams": teams,
                "winner": case["winner"],
                "reason": case["reason"],
                "roundCount": count,
            }
        )
    pairs = {tuple(sorted((row["red"], row["blue"]))) for row in entries}
    require(len(pairs) < len(entries), "No two fixtures have the same competitor pair")
    return {"version": 1, "games": games}


def export_rematches(site: Path, manifest_path: Path) -> None:
    payload = compact(project(site, json.loads(manifest_path.read_bytes()))) + b"\n"
    with NamedTemporaryFile(dir=site, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(payload)
        temp.chmod(0o644)
        temp.replace(site / "rematches.json")
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    try:
        export_rematches(args.site, args.manifest)
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.exit(1, f"Could not export rematches: {exc}\n")
