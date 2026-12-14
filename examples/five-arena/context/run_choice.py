"""Private, bounded replay study. Live calls require --live and an operator harness."""

import argparse
import json
import os
import random
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from decision import cases, decide
from ledger import CFG, ROOT, enc, pilot, require
from score_fork import evaluate

MODEL = {"luna": "gpt-6-luna", "terra": "gpt-6.1-terra", "astra": "gpt-6.3-astra"}


@lru_cache(maxsize=1)
def tokenizer():
    from tokenizers import Tokenizer

    file = ROOT / "tokenizer.json"
    require(sha256(file.read_bytes()).hexdigest() == CFG["tokenizerSha256"], "Tokenizer changed")
    return Tokenizer.from_file(str(file))


@lru_cache(maxsize=9000)
def cost(text):
    return len(tokenizer().encode(text, add_special_tokens=False).ids)


def request(path, text, model, live):
    p = ROOT / "live" / model / path
    file = p / "prompt.txt"
    if file.exists():
        require(file.read_text() == text, "Changed input")
    elif live:
        p.mkdir(parents=True, mode=0o700, exist_ok=True)
        file.write_text(text)
    else:
        raise FileNotFoundError(file)
    files = list(p.glob("*/receipt.json"))
    if not files and live:
        require(not any(f.is_dir() for f in p.iterdir()), "Unfinished run, inspect before retry")
        script = Path(os.environ["STEEL_DELEGATE_SCRIPT"]).resolve(strict=True)
        command = [
            "uv",
            "run",
            "--no-project",
            "python",
            str(script),
            "run",
            "--harness",
            "codex",
            "--model",
            MODEL[model],
            "--effort",
            "low",
            "--prompt-file",
            str(file),
            "--task-class",
            "research",
            "--lane",
            "steel-context",
            "--out-dir",
            str(p),
            "--check",
            'test -s "$HARNESS_ANSWER_FILE"',
        ]
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        with (p / "check.log").open("w") as log:
            subprocess.run(
                command, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=390, check=True
            )
        files = list(p.glob("*/receipt.json"))
    require(len(files) == 1, "No unique receipt " + str(path))
    f = files[0]
    r = pilot.read(f)
    require(
        r["input"]["sha256"] == sha256(text.encode()).hexdigest()
        and (f.parent / "prompt.md").read_text() == text,
        "Input mismatch",
    )
    require(
        r["model"] == MODEL[model]
        and r["harness"] == "codex"
        and r["outcome"] == "done"
        and r["exit_code"] == 0
        and r["check"]["passed"] is True,
        "Unexpected harness result",
    )
    require(
        r["run_id"] == f.parent.name
        and r["codex_measurement"]["tool_calls"] == 0
        and r["usage"]["input_tokens"] > 0
        and r["usage"]["output_tokens"] > 0,
        "Missing measurement",
    )
    answer = json.loads(
        (f.parent / "answer.md").read_bytes(), object_pairs_hook=pilot.unique_fields
    )
    event = pilot.read(f.with_name("event_request.json"))
    require(
        event["correlation_id"] == r["run_id"]
        and event["payload"]["model_name"] == r["codex_measurement"]["model"] == r["model"]
        and event["payload"]["response"].strip() == f.with_name("answer.md").read_text().strip()
        and r["usage"]["input_tokens"] == r["codex_measurement"]["tokens_in"]
        and r["usage"]["output_tokens"] == r["codex_measurement"]["tokens_out"],
        "Harness measurement mismatch",
    )
    return answer, dict(
        id=r["run_id"],
        model=r["model"],
        gameTokens=cost(text),
        tokens=r["usage"]["input_tokens"],
        out=r["usage"]["output_tokens"],
        ms=round(r["duration_s"] * 1000),
        published=r["event"]["emitted"],
        prompt=r["input"]["sha256"],
        response=sha256(enc(answer).encode()).hexdigest(),
    )


def clipped(entries, render, limit):
    a = []
    for e in reversed(entries):
        if cost(render([e, *a])) > limit:
            break
        a.insert(0, e)
    return a


def choose(lock, mode, window, model, live):
    cap = window - CFG["reserve"]
    require(cost(decide(lock, [])) <= cap, "Current lock exceeds budget")
    calls = []
    pulls = []

    def ask(name, txt):
        require(cost(txt) <= cap, "prompt exceeds available game budget")
        answer, call = request(Path(lock.key) / name, txt, model, live)
        calls.append(call)
        return answer

    if mode in ("Full", "Compressed", "Cold"):
        entries = (
            []
            if mode == "Cold"
            else [(e.raw if mode == "Full" else e.compact) for e in lock.history]
        )
        history = clipped(entries, lambda h: decide(lock, h), cap)
        refs = [e["ref"] for e in history]
    else:
        # Both retrieval modes see the same manifest. Bound the request before selection.
        current = [e for e in lock.history if e.case == lock.game["draw"]["id"]]
        catalog = [
            dict(e.index, match="here" if e in current else "practice") for e in lock.history
        ]

        def browse(rows):
            text = (
                "Personal Steel Onslaught playtest. Do not use tools. This is a "
                "memory request only, before picking the order. "
                "Choose a useful past turn to review by ref, or skip. The letter "
                "after the dot is your side and the number is the turn. "
                'Return one JSON object only, {"fetch":"ref"} or {"fetch":"skip"}. '
            )
            if mode == "Adaptive":
                text += (
                    "You may instead choose one cross-turn projection. Return "
                    '{"fetch":"stops"}, {"fetch":"shots"}, {"fetch":"positions"} or '
                    '{"fetch":"scores"} to review those details across the current '
                    "match. "
                )
            return (
                text
                + "\nDecision to prepare for:\n"
                + lock.prompt
                + "\nAvailable memories:\n"
                + enc(rows)
            )

        menu = clipped(catalog, browse, cap)
        refs = [e["ref"] for e in menu]
        find = browse(menu)
        selected = ask(mode + "-read-" + sha256(find.encode()).hexdigest()[:14], find)
        require(isinstance(selected, dict) and set(selected) == {"fetch"}, "Malformed retrieval")
        value = selected["fetch"]
        if value == "skip":
            history = []
        elif value in refs:
            rec = lock.lookup(value)
            history = [rec.compact]
            pulls.append(value)
        elif mode == "Adaptive" and value in ("stops", "shots", "positions", "scores"):
            entries = []
            for e in current:
                if e.id not in refs:
                    continue
                h = e.compact
                data = {
                    "stops": [s for s in h["events"] if "stopped" in s],
                    "shots": [s for s in h["events"] if "→" in s],
                    "positions": {"own": h["start"], "contacts": h["seen"]},
                    "scores": h["score"],
                }[value]
                entries.append({"ref": e.id, value: data})
            history = clipped(entries, lambda h: decide(lock, h), cap)
            pulls.append(value)
        else:
            raise ValueError("Outside visible retrieval menu")
    text = decide(lock, history)
    name = "cold" if mode == "Cold" else mode + "-play-" + sha256(text.encode()).hexdigest()[:14]
    answers = ask(name, text)
    require(
        answers.keys() == lock.schema["properties"].keys()
        and all(v in lock.schema["properties"][k]["enum"] for k, v in answers.items()),
        "Invalid order",
    )
    scoring = evaluate(lock.game, lock.turn, lock.side, answers)
    return dict(
        case=lock.key,
        name=lock.name,
        scope=lock.scope(),
        link=lock.link,
        model=MODEL[model],
        strategy=mode,
        window=window,
        refs=refs,
        fetches=pulls,
        shown=[e["ref"] for e in history],
        answer=next(iter(answers.values())),
        calls=calls,
        score=scoring,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("site", type=Path)
    parser.add_argument("--model", choices=list(MODEL), default="luna")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--windows", type=int, nargs="+", default=[2048, 8192])
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["Cold", *CFG["strategies"]],
        default=["Cold", *CFG["strategies"]],
    )
    parser.add_argument("--workers", type=int, choices=range(1, 4), default=2)
    a = parser.parse_args()
    locks = cases(a.archive, a.site)
    jobs = [(lock, m) for lock in locks for m in a.modes if not a.only or lock.key in a.only]
    require(jobs, "No cases")
    require(len(set(a.modes)) == len(a.modes), "Duplicate modes")
    random.Random(CFG["seed"]).shuffle(jobs)

    def run(job):
        lock, mode = job
        for win in a.windows:
            if mode == "Cold" and win != a.windows[0]:
                continue
            dest = ROOT / "live" / a.model / lock.key / f"{mode}-{win}.json"
            try:
                result = choose(lock, mode, win, a.model, a.live)
                if dest.exists():
                    require(pilot.read(dest) == result, "Seal changed")
                else:
                    pilot.write(dest, result)
                print(
                    lock.key,
                    mode,
                    win,
                    result["fetches"],
                    result["answer"],
                    result["score"]["rollout"]["candidate"]["result"],
                    flush=True,
                )
            except Exception as ex:
                print("FAILED", lock.key, mode, win, type(ex).__name__, str(ex)[:130], flush=True)
                return False
        return True

    with ThreadPoolExecutor(a.workers) as pool:
        result = list(pool.map(run, jobs))
    if not all(result):
        raise RuntimeError("Some decision records could not be validated")


if __name__ == "__main__":
    main()
