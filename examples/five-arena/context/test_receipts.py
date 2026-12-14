"""An offline replay must bind the original input, answer and usage to a single call."""

from hashlib import sha256

import pytest
import run_choice
from pilot import write

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("change", ["none", "input", "answer", "usage", "model", "missing"])
def test_offline_receipt_binding(tmp_path, monkeypatch, change):
    monkeypatch.setattr(run_choice, "ROOT", tmp_path)
    monkeypatch.setattr(run_choice, "cost", len)
    monkeypatch.setattr(
        run_choice.subprocess, "run", lambda *args, **kwargs: pytest.fail("dispatch")
    )
    prompt = "Choose a record"
    model = run_choice.MODEL["luna"]
    stage = tmp_path / "live" / "luna" / "case"
    run = stage / "unique-call"
    run.mkdir(parents=True)
    (stage / "prompt.txt").write_text(prompt)
    (run / "prompt.md").write_text(prompt if change != "input" else "changed")
    (run / "answer.md").write_text("{}")
    event = {
        "correlation_id": run.name,
        "payload": {"model_name": model, "response": "{}" if change != "answer" else '{"field":1}'},
    }
    write(run / "event_request.json", event)
    receipt = dict(
        input={"sha256": sha256(prompt.encode()).hexdigest()},
        model=model,
        harness="codex",
        outcome="done",
        exit_code=0,
        check={"passed": True},
        run_id=run.name,
        usage={"input_tokens": 70, "output_tokens": 2},
        codex_measurement={
            "tokens_in": 71 if change == "usage" else 70,
            "tokens_out": 2,
            "model": model if change != "model" else "other",
            "tool_calls": 0,
        },
        duration_s=2,
        event={"emitted": False},
    )
    if change != "missing":
        write(run / "receipt.json", receipt)
    if change == "none":
        answer, record = run_choice.request("case", prompt, "luna", False)
        assert answer == {} and record["tokens"] == 70 and not record["published"]
    else:
        with pytest.raises(ValueError):
            run_choice.request("case", prompt, "luna", False)
