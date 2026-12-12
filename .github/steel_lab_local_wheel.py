"""Exercise an installed squad-lab local seat against a loopback-only test provider."""

import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Any, ClassVar

MODEL = "loopback-test-pilot"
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
        assert body["model"] == MODEL and body["response_format"] == {"type": "json_object"}
        schema = json.loads(body["messages"][0]["content"].split("\n", 1)[1])
        observation = json.loads(body["messages"][1]["content"].split("\n", 1)[1])
        assert observation["phase"] == "planning" and observation["seat"] == "red"
        orders = {key: options["enum"][0] for key, options in schema["properties"].items()}
        assert orders and all(key.startswith("red-") for key in orders)
        self.requests.append(body)
        message = {"role": "assistant", "content": json.dumps(orders)}
        payload = json.dumps(
            {
                "model": "incorrect-model" if len(self.requests) == 1 else MODEL,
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
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
