"""Private ONEX game requests. Offline replay is the default."""

import json
import os
import shutil
import subprocess
import time
from hashlib import sha256
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parent / "private"
LIMITS = {"input": 10_000, "output": 240}
DELAYS = (60, 72, 90, 90, 90, 90, 90)


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(path)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def receipt_id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical ONEX UUID")
    return value


def contract_digest(schema):
    # The CLI binds the resolved JSON contract, including its extraction policy,
    # not the bare schema. Pin the wire profile so a changed policy fails closed.
    contract = {
        "output_shape": "json",
        "min_deliverable_share": 0.5,
        "markers": [],
        "json_schema": schema,
        "render_start_marker": None,
        "boundary_mode": "marker",
        "plain_text_constraints": None,
    }
    canonical = json.dumps(contract, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode()).hexdigest()


def unique_fields(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "Duplicate order field")
    return result


def accepted(path, text, schema):
    native = read(path / "receipt.json")
    receipt = native["receipt"]
    terminal = receipt["result"]["terminal_payload"]
    payload = terminal["payload"]
    check(receipt_id(native["run_id"]) == path.name == receipt["run_id"], "Run ID mismatch")
    check(
        receipt_id(native["correlation_id"])
        == receipt["correlation_id"]
        == terminal["correlation_id"],
        "Correlation ID mismatch",
    )
    check(
        (native["lane"], native["bus"], native["locus"], native["status"])
        == ("dev", "kafka", "deployed-lane", "success")
        and payload["status"] == "completed"
        and payload["truncated"] is False
        and payload["escalation_count"] == 0,
        "Wrong lane or unsuccessful request",
    )
    check(
        payload["provenance"]
        == {
            "source": "external-client",
            "source_surface": "steel-onslaught-v2",
            "traffic_class": "synthetic",
        }
        and payload["task_type"] == "research",
        "Unexpected delegation source",
    )
    check(
        all(isinstance(native[k], str) and native[k].strip() for k in ("model", "backend_id"))
        and native["model"] == payload["model_name"]
        and payload["attempts"]
        and native["backend_id"] == payload["attempts"][-1]["backend_id"],
        "Missing or inconsistent model attribution",
    )
    evidence = native["response_contract_evidence"]
    check(
        evidence == payload["response_contract_evidence"]
        and evidence["conveyed"] is True
        and evidence["validated"] is True
        and evidence["output_shape"] == "json"
        and evidence["contract_sha256"] == contract_digest(schema),
        "Unvalidated or mismatched response contract",
    )
    check(payload["prompt_text"] == text, "Receipt prompt mismatch")
    raw = (path / "result.txt").read_bytes()
    original = evidence["raw_response"]
    body = original["text"].encode()
    check(
        original["sha256"] == sha256(body).hexdigest()
        and original["utf8_bytes"] == len(body)
        and payload["response"].encode() == raw,
        "Response bytes disagree with the receipt",
    )
    answer = json.loads(raw, object_pairs_hook=unique_fields)
    check(
        json.loads(body, object_pairs_hook=unique_fields) == answer,
        "Raw response and accepted orders differ",
    )
    fields = schema["properties"]
    check(
        isinstance(answer, dict)
        and answer.keys() == fields.keys()
        and all(isinstance(v, str) and v in fields[k]["enum"] for k, v in answer.items()),
        "Answer outside order menu",
    )
    metrics = payload["metrics"]
    tokens = {key: metrics[key + "_tokens"] for key in LIMITS}
    check(
        all(type(tokens[k]) is int and 0 < tokens[k] <= cap for k, cap in LIMITS.items()),
        f"Token overrun: {tokens}",
    )
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    receipt = {
        "runId": native["run_id"],
        "correlationId": native["correlation_id"],
        "promptSha256": sha256(text.encode()).hexdigest(),
        "schemaSha256": sha256(canonical.encode()).hexdigest(),
        "answerSha256": sha256(raw).hexdigest(),
        "model": native["model"],
        "backend": native["backend_id"],
    }
    return {"answer": answer, "receipt": receipt, "tokens": tokens}


def retryable(native):
    cause = native.get("terminal_class")
    why = str(native.get("failure_reason", "")).lower()
    return native.get("attempts", []) == [] and (
        cause == "queued_not_started"
        or any(
            k in why
            for k in (
                "organic_work_in_flight",
                "check_ran_within_minimum_interval",
                "queue_budget_exhausted",
                "queued_not_started",
            )
        )
    )


def request(case: str, stage: str, text: str, schema: dict, live: bool = False) -> dict:
    for part in (case, stage):
        check(part and Path(part).name == part and part != "..", "Invalid trial path")
    root = ROOT / case / stage
    runs = root / "store" / "runs"
    inp, spec, out = (root / k for k in ("input.json", "schema.json", "accepted.json"))
    contract = {"prompt": text, "schema": schema, "request": LIMITS}
    if inp.exists():
        check(read(inp) == contract, f"Changed request at {root}")
    elif not live or runs.exists() or out.exists():
        raise FileNotFoundError(inp)
    else:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        write(inp, contract)
    if not spec.exists() and live and not runs.exists():
        write(spec, schema)
    check(read(spec) == schema, f"Changed schema at {root}")

    if out.exists():
        saved = read(out)
        result = accepted(runs / receipt_id(saved["receipt"]["runId"]), text, schema)
        check(result == saved, f"Accepted result mismatch at {root}")
        return result
    if not live:
        raise FileNotFoundError(out)

    # A process can stop after the CLI saved its receipt and before accepted.json.
    for receipt in sorted(runs.glob("*/receipt.json")):
        if read(receipt)["status"] == "success":
            result = accepted(receipt.parent, text, schema)
            write(out, result)
            return result

    # uv environments may include a different "onex" from the core package.
    local = Path.home() / ".local/bin/onex"
    cli = os.environ.get("ONEX_CLI") or (str(local) if local.is_file() else shutil.which("onex"))
    if not cli:
        raise RuntimeError("Install ONEX delegation or set ONEX_CLI")
    argv = [
        cli,
        "delegate",
        "--bus",
        "kafka",
        "--locus",
        "deployed-lane",
        "--lane",
        "dev",
        "--source",
        "external-client",
        "--source-surface",
        "steel-onslaught-v2",
        "--traffic-class",
        "synthetic",
        "--task-type",
        "research",
        "--max-tokens",
        str(LIMITS["output"]),
        "--response-contract",
        str(spec),
        "--state-root",
        str(root / "store"),
        "--prompt-file",
        "-",
        "--json",
    ]
    for attempt, delay in enumerate((*DELAYS, 0), 1):
        print("request", case, stage, attempt, flush=True)
        proc = subprocess.run(argv, input=text, text=True, capture_output=True, timeout=395)
        if not proc.stdout.strip():
            raise RuntimeError(f"Empty ONEX envelope for {case} {stage}")
        env = json.loads(proc.stdout)
        path = runs / receipt_id(env["run_id"])
        native = read(path / "receipt.json")
        check(
            native["run_id"] == path.name
            and native["correlation_id"] == receipt_id(env["correlation_id"]),
            "ONEX envelope and receipt disagree",
        )
        if proc.returncode == 0 and env.get("status") == native["status"] == "success":
            result = accepted(path, text, schema)
            write(out, result)
            print("accepted", case, stage, result["tokens"], flush=True)
            return result
        # Provider errors can quote private context. Refer the operator to the local receipt.
        if not delay or not retryable(native):
            raise RuntimeError(f"ONEX decision failed for {case} {stage}, run {path.name}")
        print("waiting", case, stage, delay, path.name, flush=True)
        time.sleep(delay)
    raise RuntimeError("ONEX retry budget exhausted")
