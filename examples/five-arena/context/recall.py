"""Three linked answers per briefing. Every request uses a new operator harness session."""

import argparse
import random
import re
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from ledger import CFG, ROOT, enc, load, pilot, require
from run_choice import MODEL, clipped, cost, request

GAMES = ["A1", "B2", "C2"]
QUERY = (
    "Personal Steel Onslaught playtest. Use only the supplied data. No tools. "
    "For each of the games A1, B2 and C2, find the earliest turn when "
    "a friendly blue unit was stopped. "
    "For that turn give the ref and ALL stopped blue IDs with their "
    "positions at the START of that turn. "
    "The code after the dot is B followed by the turn number. A stop "
    "is an explicit stopped movement, not a wait. "
    "If the history is missing or incomplete before the first "
    "evidenced stop, use null unless the record was retrieved from a "
    "complete index. "
)
FORMAT = (
    "Return only JSON "
    '{"A1":{"ref":"A1.B99","units":{"blue-9":[9,9]}},"B2":null,"C2":null}'
    " with actual values. Example is fictional.\n"
)


def stopped(e):
    return {
        k: e.compact["start"][k]
        for k in e.compact["start"]
        if any(s.startswith(k + " stopped ") for s in e.compact["events"])
    }


def truth(lock):
    result = {}
    for label in GAMES:
        e = next(x for x in lock.history if x.id.startswith(label + ".") and stopped(x))
        result[label] = {"ref": e.id, "units": stopped(e)}
    return result


def text(history, where):
    return QUERY + FORMAT + where + "\n" + enc(history)


def direct(lock, mode, w):
    records = [getattr(e, "raw" if mode == "Full" else "compact") for e in lock.history]

    def f(a):
        return text(a, "Earlier turns in chronological order, newest records retained first.")

    rows = clipped(records, f, w - CFG["reserve"])
    return f(rows), [x["ref"] for x in rows]


def lookup(lock, mode):
    if mode == "Indexed":
        menu = [[e.id, ",".join(e.index["tags"])] for e in lock.history]
        return QUERY + (
            "Before answering, choose up to 3 refs to retrieve, one per game. "
            'Return ONLY JSON {"refs":["id","id","id"]}. Here is the complete '
            "index in time order.\n" + enc(menu)
        )
    return QUERY + (
        "Before answering, choose one field projection across the three "
        "requested games. Available views: routes (start coordinates and "
        "orders), collisions (start coordinates and movement stops), "
        "observations (visible IDs), scores (points). Return ONLY JSON "
        '{"view":"name"}.'
    )


def extract(lock, mode, pick):
    require(
        isinstance(pick, dict) and set(pick) == ({"refs"} if mode == "Indexed" else {"view"}),
        "Invalid selection",
    )
    if mode == "Indexed":
        ids = pick["refs"]
        require(isinstance(ids, list) and all(isinstance(i, str) for i in ids), "Expected ref list")
        games = {i.split(".")[0] for i in ids}
        require(
            games.issubset(GAMES) and len(games) == len(ids), "Only one record per requested game"
        )
        require(
            isinstance(ids, list) and 0 <= len(ids) <= 3 and len(set(ids)) == len(ids),
            "Invalid refs",
        )
        return [lock.lookup(k).compact for k in ids]
    require(pick["view"] in ("routes", "collisions", "observations", "scores"), "Bad field")
    data = []
    for e in lock.history:
        if e.id.split(".")[0] not in GAMES:
            continue
        v = e.compact
        val = {
            "routes": dict(start=v["start"], orders=v["orders"]),
            "collisions": dict(
                start=v["start"], events=[s for s in v["events"] if " stopped " in s]
            ),
            "observations": list(v["seen"]),
            "scores": v["score"],
        }[pick["view"]]
        if pick["view"] == "collisions" and not val["events"]:
            continue
        data.append(dict(ref=e.id, data=val))
    return data


def validate_answers(answers):
    """Reject free text and malformed fields before scoring or rendering a reply."""
    require(isinstance(answers, dict) and set(answers) == set(GAMES), "Malformed answers")
    for entry in answers.values():
        if entry is None:
            continue
        require(isinstance(entry, dict) and set(entry) == {"ref", "units"}, "Invalid answer fields")
        ref, units = entry["ref"], entry["units"]
        require(
            isinstance(ref, str) and re.fullmatch(r"[A-Z][0-9]+[.]B[0-9]+", ref),
            "Invalid turn reference",
        )
        require(isinstance(units, dict) and units, "Expected unit positions")
        for key, pos in units.items():
            require(
                re.fullmatch(r"blue-[1-5]", key)
                and isinstance(pos, list)
                and len(pos) == 2
                and all(type(n) is int for n in pos),
                "Invalid position",
            )


def run(lock, model, mode, w, live):
    calls = []

    def ask(s, role):
        require(cost(s) + CFG["reserve"] <= w, "Recall prompt too large")
        a, c = request(
            Path("recall") / (mode + "-" + role + "-" + sha256(s.encode()).hexdigest()[:14]),
            s,
            model,
            live,
        )
        calls.append(c)
        return a

    if mode in ("Full", "Compressed"):
        prompt, refs = direct(lock, mode, w)
        pick = None
    else:
        pick = ask(lookup(lock, mode), "select")
        data = extract(lock, mode, pick)
        refs = [e["ref"] for e in data]
        prompt = text(data, "Retrieved from the complete index using your selection " + enc(pick))
    a = ask(prompt, "answer")
    validate_answers(a)
    expected = truth(lock)
    points = {k: int(a[k] == v and v["ref"] in refs) for k, v in expected.items()}
    return dict(
        model=MODEL[model],
        strategy=mode,
        window=w,
        scope=lock.scope(),
        calls=calls,
        selection=pick,
        shown=refs,
        answer=a,
        expected=expected,
        points=points,
        score=sum(points.values()),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("arch", type=Path)
    p.add_argument("site", type=Path)
    p.add_argument("--live", action="store_true")
    p.add_argument("--preview", action="store_true")
    p.add_argument("--models", nargs="+", choices=list(MODEL), default=["luna"])
    p.add_argument("--modes", nargs="+", choices=CFG["strategies"], default=CFG["strategies"])
    p.add_argument("--windows", nargs="+", type=int, default=CFG["windows"])
    p.add_argument("--workers", type=int, choices=[1, 2, 3], default=2)
    a = p.parse_args()
    locks, _ = load(a.arch, a.site)
    lock = next(lock for lock in locks if lock.key == "C2.B11")
    if a.preview:
        print(truth(lock))
        for m in a.modes:
            if m in ("Full", "Compressed"):
                for w in a.windows:
                    prompt, refs = direct(lock, m, w)
                    print(
                        m,
                        w,
                        len(refs),
                        cost(prompt),
                        [k for k, v in truth(lock).items() if v["ref"] in refs],
                    )
            else:
                proposal = (
                    {"refs": [t["ref"] for t in truth(lock).values()]}
                    if m == "Indexed"
                    else {"view": "collisions"}
                )
                print(
                    m,
                    cost(lookup(lock, m)),
                    cost(
                        text(
                            extract(lock, m, proposal),
                            "Retrieved from the complete index using your selection "
                            + enc(proposal),
                        )
                    ),
                )
        return

    def job(args):
        model, mode = args
        for window in a.windows:
            try:
                rec = run(lock, model, mode, window, a.live)
                path = ROOT / "live" / model / "recall" / f"{mode}-{window}.json"
                if path.exists():
                    require(pilot.read(path) == rec, "Seal mismatch")
                else:
                    pilot.write(path, rec)
                print(model, mode, window, rec["score"], rec["selection"], flush=True)
            except Exception as e:
                print("FAILED", model, mode, window, type(e).__name__, str(e)[:100], flush=True)
                return False
        return True

    pairs = [(n, m) for n in a.models for m in a.modes]
    require(len(pairs) == len(set(pairs)), "Duplicate jobs")
    random.Random(CFG["seed"]).shuffle(pairs)
    with ThreadPoolExecutor(a.workers) as pool:
        if not all(list(pool.map(job, pairs))):
            raise RuntimeError("Incomplete results")


if __name__ == "__main__":
    main()
