"""Only synthetic ONEX receipts. No live lane or local pilot installation is needed."""

import json
from hashlib import sha256
from uuid import uuid4

import pilot
import pytest

pytestmark = pytest.mark.unit
PROMPT = "Choose one."
SCHEMA = {
    "type": "object",
    "properties": {"kit": {"type": "string", "enum": ["Radar", "Plating"]}},
    "required": ["kit"],
    "additionalProperties": False,
}
RAW = '{"kit":"Radar"}'


def raw_record(text):
    return {
        "text": text,
        "utf8_bytes": len(text.encode()),
        "sha256": sha256(text.encode()).hexdigest(),
    }


@pytest.fixture
def decision(tmp_path, monkeypatch):
    return make_decision(tmp_path, monkeypatch)


def make_decision(tmp_path, monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("Receipt checks must stay offline")

    monkeypatch.setattr(pilot.subprocess, "run", forbid)
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    folder = tmp_path / "game" / "shop-red"
    identity = {"run_id": str(uuid4()), "correlation_id": str(uuid4())}
    run = folder / "store" / "runs" / identity["run_id"]
    run.mkdir(parents=True)
    evidence = {
        "conveyed": True,
        "validated": True,
        "output_shape": "json",
        "contract_sha256": "23ce95ca4c1b567164717d5c5c47a080a5ba70f423b7c4d937b407925dad2481",
        "raw_response": raw_record(RAW),
    }
    payload = {
        "prompt_text": PROMPT,
        "response": RAW,
        "status": "completed",
        "truncated": False,
        "escalation_count": 0,
        "model_name": "fixture",
        "attempts": [{"backend_id": "fake"}],
        "response_contract_evidence": evidence,
        "metrics": {"input_tokens": 9, "output_tokens": 5},
        "provenance": {
            "source": "external-client",
            "source_surface": "steel-onslaught-v2",
            "traffic_class": "synthetic",
        },
        "task_type": "research",
    }
    terminal = {"correlation_id": identity["correlation_id"], "payload": payload}
    native = {
        **identity,
        "status": "success",
        "backend_id": "fake",
        "model": "fixture",
        "lane": "dev",
        "bus": "kafka",
        "locus": "deployed-lane",
        "response_contract_evidence": evidence,
        "receipt": {**identity, "result": {"terminal_payload": terminal}},
    }
    pilot.write(
        folder / "input.json", {"prompt": PROMPT, "schema": SCHEMA, "request": pilot.LIMITS}
    )
    pilot.write(folder / "schema.json", SCHEMA)
    pilot.write(run / "receipt.json", native)
    (run / "result.txt").write_bytes(RAW.encode())
    return run, native, payload, evidence


def test_recovery_and_offline_replay_detect_replaced_answer(decision):
    run, *_ = decision
    args = ("game", "shop-red", PROMPT, SCHEMA)
    # Recovery from a durable receipt must not dispatch another request.
    recovered = pilot.request(*args, live=True)
    assert recovered["answer"] == {"kit": "Radar"}
    assert pilot.request(*args) == recovered
    alternate = '{"kit":"Plating"}'
    (run / "result.txt").write_bytes(alternate.encode())
    recovered["answer"] = json.loads(alternate)
    recovered["receipt"]["answerSha256"] = raw_record(alternate)["sha256"]
    pilot.write(run.parents[2] / "accepted.json", recovered)
    with pytest.raises(ValueError, match="Response bytes"):
        pilot.request(*args)


@pytest.mark.parametrize(
    ("section", "key", "bad"),
    [
        (1, "lane", "wrong"),
        (1, "backend_id", "other-provider"),
        (1, "model", " "),
        (1, "run_id", "../bad"),
        (1, "correlation_id", "123"),
        (1, "correlation_id", str(uuid4())),
        (2, "truncated", True),
        (2, "escalation_count", 1),
        (2, "metrics", {"input_tokens": 10, "output_tokens": 241}),
        (2, "prompt_text", "substituted"),
        (2, "response_contract_evidence", {}),
        (3, "validated", "true"),
        (3, "conveyed", 1),
        (3, "raw_response", raw_record('{"kit":"Plating"}')),
        (3, "raw_response", raw_record(RAW) | {"sha256": "0" * 64}),
    ],
)
def test_invalid_receipt(decision, section, key, bad):
    run, native, *_ = decision
    decision[section][key] = bad
    pilot.write(run / "receipt.json", native)
    with pytest.raises(ValueError):
        pilot.accepted(run, PROMPT, SCHEMA)


def test_different_schema_allowing_same_order_is_rejected(decision):
    run, *_ = decision
    with pytest.raises(ValueError, match="response contract"):
        pilot.accepted(run, PROMPT, SCHEMA | {"additionalProperties": True})


@pytest.mark.parametrize("text", ['{"kit":"Fake"}', '{"kit":"Plating","kit":"Radar"}'])
def test_bad_order_even_if_receipt_claims_success(decision, text):
    run, native, payload, evidence = decision
    payload["response"] = text
    evidence["raw_response"] = raw_record(text)
    (run / "result.txt").write_bytes(text.encode())
    pilot.write(run / "receipt.json", native)
    with pytest.raises(ValueError):
        pilot.accepted(run, PROMPT, SCHEMA)
