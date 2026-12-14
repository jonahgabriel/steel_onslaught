"""Exercise a local pilot's per-seat generation settings on the HTTP wire and on resume."""

from __future__ import annotations

import json
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from click.testing import CliRunner

from steel_onslaught.cli import main

pytestmark = pytest.mark.integration


def test_local_generation_follows_provider_across_seats_and_separates_cached_runs(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str, int, object, int, object]] = []

    class LocalModel(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            system, user = body["messages"]
            choices = json.loads(system["content"].splitlines()[-1])["properties"]
            public = json.loads(user["content"].splitlines()[-1])
            calls.append(
                (
                    body["model"],
                    public["seat"],
                    public["round"],
                    body.get("chat_template_kwargs", "absent"),
                    body["max_tokens"],
                    body["response_format"],
                )
            )
            answer = {tank: option["enum"][0] for tank, option in choices.items()}
            data = json.dumps(
                {
                    "model": body["model"],
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": json.dumps(answer)},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:
            pass

    manifest = tmp_path / "seats.yaml"
    output = tmp_path / "output"
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            args = [
                "squad-lab",
                "run",
                str(manifest),
                "--output-dir",
                str(output),
                "--endpoint",
                f"LOCAL_TEST=http://127.0.0.1:{server.server_port}/v1/chat/completions",
            ]

            def run() -> list[dict[str, Any]]:
                result = CliRunner().invoke(main, args)
                assert result.exit_code == 0, result.output or repr(result.exception)
                rows: list[dict[str, Any]] = json.loads((output / "report.json").read_bytes())[
                    "cases"
                ]
                return rows

            ids: list[set[str]] = []
            for receiver_option in ("\n  generation: {enable_thinking: false}", ""):
                manifest.write_text(
                    "version: squad-lab.v1\nid: local-probe\nevaluation: {id: freight}\n"
                    "receiver:\n  kind: local\n  model: receiver-local\n  endpoint_env: LOCAL_TEST"
                    f"{receiver_option}\n"
                    "opponent:\n  kind: local\n  model: opponent-local\n"
                    "  endpoint_env: LOCAL_TEST\n"
                    "  generation: {enable_thinking: true}\n"
                    "seat_swaps: true\narms: [{id: control}]\n"
                )
                calls.clear()
                rows = run()
                ids.append({r["case_id"] for r in rows})
                assert {r["receiver_seat"] for r in rows} == {"red", "blue"}
                assert len(ids[-1]) == 2
                expected: Counter[tuple[str, str, int]] = Counter()
                for row in rows:
                    game = json.loads((output / row["file"]).read_bytes())["result"]
                    for seat, pilot in game["seats"].items():
                        for turn in game["rounds"]:
                            expected[pilot["model"], seat, turn["number"]] += 1
                assert Counter((m, s, n) for m, s, n, *_ in calls) == expected
                for model, _, _, template, cap, mode in calls:
                    if isinstance(template, dict):
                        assert type(template["enable_thinking"]) is bool
                    if model == "opponent-local":
                        assert template == {"enable_thinking": True}
                    else:
                        assert template == (
                            {"enable_thinking": False} if receiver_option else "absent"
                        )
                    assert cap == 4096 and mode == {"type": "json_object"}
                calls.clear()
                assert run() == rows
                assert not calls
            assert ids[0].isdisjoint(ids[1])
            assert len(list((output / "cases").glob("*.json"))) == 4
        finally:
            server.shutdown()
            thread.join()
