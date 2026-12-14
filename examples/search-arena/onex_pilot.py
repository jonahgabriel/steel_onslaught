"""Structured arena decisions through the installed ONEX delegation product."""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from search_rules import Json

from steel_onslaught.v2.pilots import PilotError
from steel_onslaught.v2.transfer_runner import _digest, _sha


class OnexPilot:
    """Share routing configuration between seats, retaining a receipt per decision."""

    def __init__(
        self, lane: str | None, state_root: Path | None = None, executable: str = "onex"
    ) -> None:
        self.lane = lane
        self.executable = executable
        self.state_root = (
            state_root or Path(os.environ.get("ONEX_STATE_DIR") or Path.home() / ".onex_state")
        ).resolve()
        self.calls: list[Json] = []

    def complete(self, prompt: str, schema: Json, seat: str, number: int | None) -> str:
        transport = (
            ["--bus", "kafka", "--locus", "deployed-lane", "--lane", self.lane]
            if self.lane
            else ["--bus", "inmemory", "--locus", "in-process"]
        )
        with tempfile.TemporaryDirectory(prefix="steel-onex-") as temp:
            contract = Path(temp) / "contract.json"
            contract.write_text(json.dumps(schema), encoding="utf-8")
            argv = [
                self.executable,
                "delegate",
                *transport,
                "--source",
                "external-client",
                "--source-surface",
                "steel-onslaught-v2",
                "--traffic-class",
                "synthetic",
                "--task-type",
                "research",
                "--response-contract",
                str(contract),
                "--state-root",
                str(self.state_root),
                "--prompt-file",
                "-",
                "--json",
            ]
            try:
                result = subprocess.run(
                    argv, input=prompt, capture_output=True, text=True, timeout=390, check=False
                )
            except FileNotFoundError as error:
                raise PilotError(
                    "Install the ONEX CLI and configure a delegation model."
                ) from error
            except subprocess.TimeoutExpired as error:
                raise PilotError("Timed out waiting for the ONEX delegation receipt.") from error

        # ONEX writes one normalized receipt and answer for both execution loci.
        # Its stdout envelope supplies the IDs, including when admission refused the run.
        if not result.stdout.strip():
            raise PilotError("No ONEX receipt. Pass the installed delegation CLI with --onex-cli.")
        try:
            envelope = json.loads(result.stdout)
            run_id = str(UUID(envelope["run_id"]))
            correlation = str(UUID(envelope["correlation_id"]))
            run = self.state_root / "runs" / run_id
            receipt = json.loads((run / "receipt.json").read_bytes())
            if receipt["run_id"] != run_id or receipt["correlation_id"] != correlation:
                raise ValueError("receipt identity mismatch")
            if (
                result.returncode
                or envelope.get("status") != "success"
                or receipt["status"] != "success"
            ):
                cause = receipt.get("terminal_failure_cause") or receipt["status"]
                raise PilotError(f"ONEX delegation {run_id} did not complete ({cause}).")
            evidence = receipt["response_contract_evidence"]
            if evidence["validated"] is not True or evidence["conveyed"] is not True:
                raise ValueError("missing response-contract validation")
            if receipt["locus"] != ("deployed-lane" if self.lane else "in-process") or (
                self.lane and receipt["lane"] != self.lane
            ):
                raise ValueError("unexpected delegation locus or lane")
            model, backend = receipt["model"], receipt["backend_id"]
            if not all(isinstance(s, str) and s.strip() for s in (model, backend)):
                raise ValueError("missing model or backend attribution")
            answer = (run / "result.txt").read_text(encoding="utf-8")
            if not isinstance(json.loads(answer), dict):
                raise ValueError("expected a JSON object")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise PilotError("ONEX did not return an attributable, validated decision.") from error
        self.calls.append(
            {
                "seat": seat,
                "round": number,
                "runId": run_id,
                "correlationId": correlation,
                "model": model,
                "backend": backend,
                "locus": receipt["locus"],
                "promptSha256": _sha(prompt.encode()),
                "schemaSha256": _digest(schema),
                "answerSha256": _sha(answer.encode()),
            }
        )
        return answer
