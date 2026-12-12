"""Frozen inputs and restartable, bounded dispatch for the squad transfer lab."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from importlib import metadata, resources
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from steel_onslaught.v2 import squad_rules as rules
from steel_onslaught.v2.pilots import PilotError
from steel_onslaught.v2.transfer_analysis import analyze_transfer
from steel_onslaught.v2.transfer_context import (
    QUESTION_CATALOG,
    Transcript,
    build_context,
    decode_corpora,
)
from steel_onslaught.v2.transfer_contract import Arm, Experiment, corpus_paths, load_manifests
from steel_onslaught.v2.transfer_match import make_requester, run_transfer_case

type Json = dict[str, Any]


def _bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _digest(value: object) -> str:
    return _sha(_bytes(value))


def _implementation(paths: Sequence[str]) -> str:
    package = resources.files("steel_onslaught")
    return _digest({p: _sha(package.joinpath(p).read_bytes()) for p in paths})


def _versions() -> Json:
    return {
        "rules_sha256": _implementation(
            (
                "immutable.py",
                "events/envelope.py",
                "events/factory.py",
                "v2/squad_workflow/__init__.py",
                "v2/rules.py",
                "v2/squad_rules.py",
                "v2/squad_workflow/workflow.py",
                "v2/squad_workflow/handler.py",
                "v2/squad_workflow/models.py",
                "v2/squad_workflow/contract.yaml",
            )
        ),
        "pilot_sha256": _implementation(
            (
                "match/composition.py",
                "contracts/application.py",
                "v2/transfer_runner.py",
                "v2/pilots.py",
                "v2/squad_experiment.py",
                "v2/transfer_match.py",
                "v2/transfer_context.py",
                "v2/transfer_contract.py",
                "v2/transfer_local.py",
                "llm/client_http.py",
                "llm/schemas.py",
            )
        ),
        "runtime_versions": {
            p: metadata.version(p)
            for p in (
                "omnibase-core",
                "omnibase-spi",
                "pydantic",
                "pydantic-core",
                "PyYAML",
                "httpx",
                "httpcore",
            )
        },
    }


def _codex_version() -> str:
    executable = shutil.which("codex")
    if executable is None:
        raise ValueError("Install the Codex CLI before running a Codex seat.")
    try:
        probe = subprocess.run(
            [executable, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Could not identify the installed Codex CLI version.") from None
    version = re.fullmatch(rb"codex-cli ([0-9A-Za-z.+-]+)\s*", probe.stdout)
    if not version:
        raise ValueError("The installed Codex CLI returned an unrecognized version.")
    return version[1].decode("ascii")


def _initial(experiment: Experiment) -> rules.State:
    e = experiment.evaluation
    return rules.initial_state(e.roster, e.mirrored, size=e.size, guilds=e.guilds)


@dataclass(frozen=True)
class PreparedCase:
    """One scheduled match with its prevalidated teacher material and provider bindings."""

    case_id: str
    experiment: Experiment
    arm: Arm
    receiver_seat: rules.Team
    repeat: int
    sources: tuple[Transcript, ...]
    inputs: Json
    codex_home: Path | None = field(repr=False)
    endpoint_values: Mapping[str, str] = field(repr=False)

    def play(self) -> Json:
        return run_transfer_case(
            self.case_id,
            self.experiment,
            self.arm,
            self.receiver_seat,
            self.repeat,
            sources=self.sources,
            codex_home=self.codex_home,
            endpoint_values=self.endpoint_values,
        )

    def identity(self) -> Json:
        return {
            "case_id": self.case_id,
            "experiment_id": self.experiment.id,
            "arm": self.arm.id,
            "receiver_seat": self.receiver_seat,
            "repeat": self.repeat,
            "inputs": self.inputs,
        }


def _prepare(
    inputs: Sequence[str | Path],
    codex_home: Path | None,
    endpoints: Mapping[str, str],
    lookup: Callable[[str], str | None] | None,
) -> tuple[list[PreparedCase], dict[str, bytes]]:
    manifests = load_manifests(inputs)
    versions = _versions()
    codex_version: str | None = None
    artifacts: dict[str, bytes] = {}
    raw_files: dict[Path, str] = {}
    cases: list[PreparedCase] = []
    heldout_groups: set[str] = set()
    heldout_initials: set[str] = set()
    for path, exp in manifests:
        manifest = _bytes(exp.model_dump(mode="json"))
        manifest_hash = _sha(manifest)
        artifacts[manifest_hash] = manifest
        heldout_groups.update((exp.id, exp.evaluation.id))
        heldout_initials.add(_digest(_initial(exp).model_dump(mode="json")))
        targets: dict[str, str] = {}
        for provider in (exp.receiver, exp.opponent):
            env = provider.endpoint_env
            if env:
                url = endpoints.get(env) or (lookup(env) if lookup else None)
                if url:
                    targets[env] = url
            try:
                make_requester(provider, codex_home=codex_home, endpoint_values=targets)
            except ValidationError:
                # Pydantic's validation text can include the supplied endpoint.
                raise ValueError(
                    f"Invalid configuration for the {provider.kind} provider."
                ) from None
            if provider.kind == "codex" and codex_version is None:
                codex_version = _codex_version()
        common = {
            "version": "squad-lab-inputs.v1",
            **versions,
            "manifest_sha256": manifest_hash,
            "evaluation": exp.evaluation.model_dump(mode="json"),
            "receiver": exp.receiver.model_dump(mode="json"),
            "opponent": exp.opponent.model_dump(mode="json"),
            "endpoint_sha256": {k: _sha(v.encode()) for k, v in targets.items()},
        }
        if "codex" in (exp.receiver.kind, exp.opponent.kind):
            common["codex_cli_version"] = codex_version
        seats: tuple[rules.Team, ...] = ("red", "blue") if exp.seat_swaps else ("red",)
        for arm in exp.arms:
            digests = []
            for file in corpus_paths(path, arm):
                if file not in raw_files:
                    data = file.read_bytes()
                    raw_files[file] = _sha(data)
                    artifacts[raw_files[file]] = data
                digests.append(raw_files[file])
            recipe = {**common, "variant": arm.model_dump(mode="json"), "corpus_sha256": digests}
            for repeat in range(1, exp.repeats + 1):
                for seat in seats:
                    case_id = _digest([exp.id, arm.id, seat, repeat, recipe])
                    cases.append(
                        PreparedCase(
                            case_id, exp, arm, seat, repeat, (), recipe, codex_home, targets
                        )
                    )
    ids = {c.case_id for c in cases}
    decoded: dict[tuple[str, ...], tuple[Transcript, ...]] = {}
    for i, case in enumerate(cases):
        corpus = tuple(case.inputs["corpus_sha256"])
        if corpus not in decoded:
            decoded[corpus] = decode_corpora(
                [artifacts[x] for x in corpus],
                heldout_case_ids=ids,
                heldout_group_ids=heldout_groups,
                heldout_initials=heldout_initials,
            )
        cases[i] = replace(case, sources=decoded[corpus])
    cases.sort(key=lambda c: (c.experiment.id, c.arm.id, c.repeat, c.receiver_seat))
    return cases, artifacts


def _publish(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _writer(directory: Path) -> Iterator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".writer.lock").open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another transfer runner owns this output directory.") from None
        yield


def _check_pilots(case: PreparedCase, result: Json) -> None:
    briefing = result["briefing"]
    questions = briefing["selected"]
    offered = list(QUESTION_CATALOG) if case.arm.briefing == "questions" else []
    if (
        (briefing["mode"], briefing["seat"], briefing["model"], briefing["offered"])
        != (
            case.arm.briefing,
            case.receiver_seat,
            case.experiment.receiver.model or "scripted",
            offered,
        )
        or not isinstance(questions, list)
        or any(q not in offered for q in questions)
    ):
        raise ValueError("Recorded briefing differs from the requested condition.")
    sources = case.sources if case.arm.briefing == "none" or questions else ()
    context = build_context(sources, case.arm.context_bytes, questions=questions)
    if context != result["context"]:
        raise ValueError("Recorded transfer context differs from the frozen sources.")
    for side in rules.TEAMS:
        receiver = side == case.receiver_seat
        role = "receiver" if receiver else "opponent"
        provider = case.experiment.receiver if receiver else case.experiment.opponent
        model = provider.model or "scripted"
        seat = result["seats"][side]
        digest = context["sha256"] if receiver and provider.kind != "scripted" else _sha(b"")
        size = context["bytes"] if receiver else 0
        strategy_receipt = {}
        if receiver and case.arm.strategy_prompt is not None:
            strategy = case.arm.strategy_prompt.encode("utf-8")
            strategy_receipt = {
                "strategyPromptBytes": len(strategy),
                "strategyPromptSha256": _sha(strategy),
            }
        receipts = (
            [
                {"round": i + 1, "contextBytes": size, "contextSha256": digest, **strategy_receipt}
                for i in range(len(result["rounds"]))
            ]
            if provider.kind != "scripted"
            else []
        )
        calls = len(receipts) + int(
            bool(receipts) and receiver and case.arm.briefing == "questions"
        )
        winner = result["winner"]
        outcome = "draw" if winner == "draw" else ("win" if winner == side else "loss")
        if (result["pilots"][side], seat["role"], seat["model"], seat["kind"], seat["outcome"]) != (
            model,
            role,
            model,
            provider.kind,
            outcome,
        ) or (seat["contextSha256"], seat["planningReceipts"], seat["modelPromptCalls"]) != (
            digest,
            receipts,
            calls,
        ):
            raise ValueError("Seat identity, delivery receipts or outcome disagrees with the case.")


def _check_battle(case: PreparedCase, result: Json) -> None:
    _check_pilots(case, result)
    state = _initial(case.experiment)
    if result["id"] != case.case_id or state.model_dump(mode="json") != result["initial"]:
        raise ValueError("Case identity or frozen opening disagrees with its result.")
    for row in result["rounds"]:
        turn = rules.Round.model_validate(row)
        if state.winner or rules.resolve_round(state, turn.orders) != turn:
            raise ValueError("Stored public round differs from its accepted orders.")
        state = turn.state
    if state.winner is None or (state.winner, state.reason) != (result["winner"], result["reason"]):
        raise ValueError("The recorded terminal result disagrees with its rounds.")


def _cached(directory: Path, case: PreparedCase, file: Path) -> bool:
    if not file.exists():
        return False
    data = file.read_bytes()
    try:
        record = json.loads(data)
        if record["version"] != "squad-lab-case.v1" or any(
            record[k] != v for k, v in case.identity().items()
        ):
            raise ValueError("Case identity changed.")
        if _digest(record["result"]) != record["result_sha256"]:
            raise ValueError("Case checksum changed.")
        _check_battle(case, record["result"])
    except (ValueError, TypeError, KeyError, AttributeError):
        invalid = directory / "invalid" / f"{case.case_id}-{_sha(data)}.json"
        invalid.parent.mkdir(exist_ok=True)
        os.replace(file, invalid)
        return False
    return True


def _failure_category(exc: Exception) -> str:
    if not isinstance(exc, PilotError):
        return type(exc).__name__
    # Only the codes are public. A provider or injected test can raise any message.
    message = str(exc).lower()
    categories = (
        ("authentication", ("sign-in", "login", "http 401", "http 403")),
        ("capacity", ("usage limit", "rate limit", "http 429", "quota")),
        ("timeout", ("timeout", "timed out", "http 408")),
        ("model_mismatch", ("did not confirm",)),
        ("invalid_choice", ("unavailable", "illegal order")),
        (
            "invalid_response",
            ("malformed", "invalid response", "incomplete", "json object", "usable order"),
        ),
        ("transport", ("network", "transport", "request failed")),
    )
    return next(
        (code for code, terms in categories if any(t in message for t in terms)), "pilot_failure"
    )


def run_lab(
    inputs: Sequence[str | Path],
    output_dir: Path,
    *,
    jobs: int = 1,
    model_jobs: int = 1,
    execute: Callable[[PreparedCase], Json] | None = None,
    codex_home: Path | None = None,
    endpoint_values: Mapping[str, str] | None = None,
    endpoint_lookup: Callable[[str], str | None] | None = None,
) -> Json:
    """Preflight the whole batch, then resume valid results and publish independent matches."""
    if any(type(n) is not int or not 1 <= n <= 16 for n in (jobs, model_jobs)):
        raise ValueError("jobs and model_jobs must be integers from 1 to 16.")
    with _writer(output_dir):
        cases, artifacts = _prepare(inputs, codex_home, endpoint_values or {}, endpoint_lookup)
        for digest, data in artifacts.items():
            path = output_dir / "inputs" / f"{digest}.json"
            if path.exists() and path.read_bytes() != data:
                raise ValueError("A frozen input snapshot has changed; restore its original bytes.")
            if not path.exists():
                _publish(path, data)
        rows: dict[str, Json] = {}
        pending = []
        for c in cases:
            relative = f"cases/{c.case_id}.json"
            ready = _cached(output_dir, c, output_dir / relative)
            rows[c.case_id] = {
                **c.identity(),
                "status": "complete" if ready else "pending",
                "file": relative if ready else None,
            }
            if not ready:
                pending.append(c)

        def checkpoint() -> Json:
            report = {
                "version": "squad-lab-report.v1",
                "complete": all(row["status"] == "complete" for row in rows.values()),
                "cases": list(rows.values()),
            }
            _publish(output_dir / "report.json", _bytes(report))
            return report

        model_slots = threading.BoundedSemaphore(model_jobs)

        def run(c: PreparedCase) -> Json:
            live = (
                c.experiment.receiver.kind != "scripted" or c.experiment.opponent.kind != "scripted"
            )
            with model_slots if live else nullcontext():
                result = execute(c) if execute is not None else c.play()
            _check_battle(c, result)
            return result

        if pending:
            (output_dir / "analysis.json").unlink(missing_ok=True)
        report = checkpoint()
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(run, c): c for c in pending}
            for future in as_completed(futures):
                case = futures[future]
                row = rows[case.case_id]
                try:
                    result = future.result()
                except Exception as error:
                    # Provider bodies and exception messages may contain credentials or prompts.
                    record = {
                        "version": "squad-lab-failure.v1",
                        **case.identity(),
                        "error": type(error).__name__,
                        "category": _failure_category(error),
                    }
                    row.update(status="failed", file=f"failures/{case.case_id}.json")
                else:
                    record = {
                        "version": "squad-lab-case.v1",
                        **case.identity(),
                        "result": result,
                        "result_sha256": _digest(result),
                    }
                    row.update(status="complete", file=f"cases/{case.case_id}.json")
                _publish(output_dir / row["file"], _bytes(record))
                if row["status"] == "complete":
                    (output_dir / "failures" / f"{case.case_id}.json").unlink(missing_ok=True)
                report = checkpoint()
        _publish(output_dir / "analysis.json", _bytes(analyze_transfer(output_dir / "report.json")))
        return report
