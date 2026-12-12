"""Exercise an installed squad-lab local seat against a loopback-only test provider."""

import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Any, ClassVar

MODEL = "loopback-test-pilot"
OPPONENT = "loopback-opponent"
STRATEGY = "Choose a covered step toward the relay — check the walls."
MANIFEST = f"""version: squad-lab.v1
id: installed-local-test
evaluation: {{id: local-test-board, size: 20}}
receiver: {{kind: local, model: {MODEL}, endpoint_env: LOCAL_TEST_URL}}
opponent: {{kind: scripted}}
seat_swaps: false
arms: [{{id: control}}]
"""


class MenuProvider(BaseHTTPRequestHandler):
    requests: ClassVar[list[dict[str, Any]]] = []

    def do_POST(self) -> None:
        assert self.path == "/v1/chat/completions" and "Authorization" not in self.headers
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] in (MODEL, OPPONENT) and body["response_format"] == {
            "type": "json_object"
        }
        schema = json.loads(body["messages"][0]["content"].split("\n", 1)[1])
        observation = json.loads(body["messages"][1]["content"].split("\n", 1)[1])
        assert observation["phase"] == "planning" and observation["seat"] in ("red", "blue")
        orders = {key: options["enum"][0] for key, options in schema["properties"].items()}
        assert orders and all(key.startswith(observation["seat"] + "-") for key in orders)
        self.requests.append(body)
        message = {"role": "assistant", "content": json.dumps(orders)}
        payload = json.dumps(
            {
                "model": "incorrect-model" if len(self.requests) == 1 else body["model"],
                "choices": [{"message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


def check_strategy(so: Path, directory: Path, endpoint: str) -> None:
    manifest = directory / "strategy.yaml"
    output = directory / "strategy-run"
    manifest_base = MANIFEST.replace(
        "opponent: {kind: scripted}",
        f"opponent: {{kind: local, model: {OPPONENT}, endpoint_env: LOCAL_TEST_URL}}",
    ).replace("seat_swaps: false", "seat_swaps: true")
    command = [str(so), "squad-lab", "run", str(manifest), "--output-dir", str(output)]
    command.extend(["--endpoint", endpoint])
    previous_ids: set[str] = set()
    for strategy in (None, STRATEGY):
        manifest.write_text(
            manifest_base
            if strategy is None
            else manifest_base.replace(
                "{id: control}", "{id: control, strategy_prompt: " + json.dumps(strategy) + "}"
            ),
            encoding="utf-8",
        )
        start = len(MenuProvider.requests)
        subprocess.run(command, cwd=directory, check=True, timeout=90)
        report = json.loads((output / "report.json").read_bytes())
        assert report["complete"]
        assert {r["receiver_seat"] for r in report["cases"]} == {"red", "blue"}
        assert len(report["cases"]) == 2
        expected = Counter()
        for row in report["cases"]:
            assert row["case_id"] not in previous_ids
            previous_ids.add(row["case_id"])
            assert row["inputs"]["variant"].get("strategy_prompt") == strategy
            result = json.loads((output / row["file"]).read_bytes())["result"]
            for seat, record in result["seats"].items():
                receiver = seat == row["receiver_seat"]
                model = MODEL if receiver else OPPONENT
                delivered = strategy if receiver else None
                assert record["model"] == model
                assert len(record["planningReceipts"]) == len(result["rounds"]) > 0
                for number, receipt in enumerate(record["planningReceipts"], 1):
                    expected[(model, seat, number, delivered)] += 1
                    assert receipt["contextBytes"] == 0
                    if delivered is None:
                        assert "strategyPromptBytes" not in receipt
                        assert "strategyPromptSha256" not in receipt
                    else:
                        value = delivered.encode("utf-8")
                        assert receipt["strategyPromptBytes"] == len(value)
                        assert receipt["strategyPromptSha256"] == hashlib.sha256(value).hexdigest()
        actual = Counter()
        for body in MenuProvider.requests[start:]:
            observation = json.loads(body["messages"][1]["content"].split("\n", 1)[1])
            value = observation.get("strategyPrompt")
            assert value is not None or "strategyPrompt" not in observation
            actual[(body["model"], observation["seat"], observation["round"], value)] += 1
        assert actual == expected
        end = len(MenuProvider.requests)
        subprocess.run(command, cwd=directory, check=True, timeout=90)
        assert len(MenuProvider.requests) == end
    print(
        "Installed tactical strategy: two control and two treatment matches, both seats; "
        "wire text and every public receipt matched. Both resumes made zero calls."
    )


def main() -> None:
    so = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory() as temp, HTTPServer(("127.0.0.1", 0), MenuProvider) as server:
        directory = Path(temp)
        manifest_file = directory / "case.yaml"
        manifest_file.write_text(MANIFEST, encoding="utf-8")
        endpoint = f"LOCAL_TEST_URL=http://127.0.0.1:{server.server_port}/v1/chat/completions"
        command = [
            str(so),
            "squad-lab",
            "run",
            "case.yaml",
            "--output-dir",
            "out",
            "--endpoint",
            endpoint,
        ]
        kwargs = {"cwd": directory, "env": {"PATH": os.defpath, "NO_PROXY": "*"}, "timeout": 90}
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            failed = subprocess.run(command, **kwargs)
            [row] = json.loads((directory / "out/report.json").read_bytes())["cases"]
            failure = json.loads((directory / "out" / row["file"]).read_bytes())
            requests = MenuProvider.requests
            assert failed.returncode == 1 and len(requests) == 1
            assert row["status"] == "failed" and failure["error"] == "PilotError"

            subprocess.run(command, check=True, **kwargs)
            [retried] = json.loads((directory / "out/report.json").read_bytes())["cases"]
            assert retried["case_id"] == row["case_id"] and retried["status"] == "complete"
            original_file = directory / "out" / retried["file"]
            original = original_file.read_bytes()
            case = json.loads(original)["result"]
            red, blue = case["seats"]["red"], case["seats"]["blue"]
            assert (red["kind"], red["model"], red["role"]) == ("local", MODEL, "receiver")
            assert (blue["kind"], blue["modelPromptCalls"]) == ("scripted", 0)
            calls = red["modelPromptCalls"]
            assert calls == len(case["rounds"]) == len(requests) - 1 and calls > 0
            assert all("chat_template_kwargs" not in body for body in requests)
            assert requests[0] == requests[1]
            baseline = requests[1:]

            subprocess.run(command, check=True, **kwargs)
            assert len(requests) == calls + 1

            manifest_file.write_text(
                MANIFEST.replace(
                    "endpoint_env: LOCAL_TEST_URL}",
                    "endpoint_env: LOCAL_TEST_URL, generation: {enable_thinking: false}}",
                ),
                encoding="utf-8",
            )
            subprocess.run(command, check=True, **kwargs)
            [configured] = json.loads((directory / "out/report.json").read_bytes())["cases"]
            assert (
                configured["case_id"] != retried["case_id"] and configured["status"] == "complete"
            )
            assert configured["inputs"]["receiver"]["generation"] == {"enable_thinking": False}
            updated = requests[calls + 1 :]
            assert updated == [
                body | {"chat_template_kwargs": {"enable_thinking": False}} for body in baseline
            ]
            configured_case = json.loads((directory / "out" / configured["file"]).read_bytes())[
                "result"
            ]
            assert configured_case["seats"]["red"]["modelPromptCalls"] == len(updated)
            assert (
                configured_case["rounds"] == case["rounds"]
                and original_file.read_bytes() == original
            )

            subprocess.run(command, check=True, **kwargs)
            assert len(requests) == 1 + calls * 2
            print(
                f"Local stub: rejected incorrect model ID; retry completed {calls} rounds "
                f"with {calls} successful requests. Changing only enable_thinking created a new "
                f"case; all {calls} wire requests differed solely by chat_template_kwargs. "
                "Both resumes made zero requests; original recording preserved."
            )
            check_strategy(so, directory, endpoint)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
