"""Exercise an installed squad-lab local seat against a loopback-only test provider."""

import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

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
    requests = 0

    def do_POST(self) -> None:
        assert self.path == "/v1/chat/completions" and "Authorization" not in self.headers
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == MODEL and body["response_format"] == {"type": "json_object"}
        schema = json.loads(body["messages"][0]["content"].split("\n", 1)[1])
        observation = json.loads(body["messages"][1]["content"].split("\n", 1)[1])
        assert observation["phase"] == "planning" and observation["seat"] == "red"
        orders = {key: options["enum"][0] for key, options in schema["properties"].items()}
        assert orders and all(key.startswith("red-") for key in orders)
        type(self).requests += 1
        message = {"role": "assistant", "content": json.dumps(orders)}
        payload = json.dumps(
            {
                "model": "incorrect-model" if self.requests == 1 else MODEL,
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
        (directory / "case.yaml").write_text(MANIFEST, encoding="utf-8")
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
            assert failed.returncode == 1 and MenuProvider.requests == 1
            assert row["status"] == "failed" and failure["error"] == "PilotError"

            subprocess.run(command, check=True, **kwargs)
            [retried] = json.loads((directory / "out/report.json").read_bytes())["cases"]
            assert retried["case_id"] == row["case_id"] and retried["status"] == "complete"
            case = json.loads((directory / "out" / retried["file"]).read_bytes())["result"]
            red, blue = case["seats"]["red"], case["seats"]["blue"]
            assert (red["kind"], red["model"], red["role"]) == ("local", MODEL, "receiver")
            assert (blue["kind"], blue["modelPromptCalls"]) == ("scripted", 0)
            calls = red["modelPromptCalls"]
            assert calls == len(case["rounds"]) == MenuProvider.requests - 1 and calls > 0

            subprocess.run(command, check=True, **kwargs)
            assert MenuProvider.requests == calls + 1
            print(
                f"Local stub: rejected incorrect model ID; retry completed {calls} rounds "
                f"with {calls} successful requests; replay resume made zero calls."
            )
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
