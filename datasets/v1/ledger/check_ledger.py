"""Recount known-ID reachability, grade visible evidence, and sum all model calls."""

import csv
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GAMES = ("A1", "B2", "C2")
MODELS = ("Luna", "Terra", "Astra")
METHODS = ("full", "compact", "tagged", "movement")
LOOKUPS = ("tagged", "movement")
SMALL, LARGE = 2048, 131072
RESERVE = 240


def need(ok, message):
    if not ok:
        raise ValueError(message)


def read_csv(name, fields):
    with (ROOT / name).open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        need(reader.fieldnames == fields.split(), f"Wrong header in {name}")
        data = list(reader)
    for row in data:
        need(None not in row and all(row.values()), f"Malformed row in {name}")
    return data


def read_json(name):
    def unique(pairs):
        obj = dict(pairs)
        need(len(obj) == len(pairs), f"Repeated key in {name}")
        return obj

    return json.loads((ROOT / name).read_text(encoding="utf-8"), object_pairs_hook=unique)


def count(value):
    need(re.fullmatch(r"[1-9][0-9]*", value), "Positive integer expected")
    return int(value)


def game(ref):
    return ref.split(".")[0]


def coverage():
    """Reuse exported token measurements. Each history entry is one probe."""
    raw = read_csv("turn-costs.csv", "ref question full compact tag field directory")
    costs = {r["ref"]: {k: count(v) for k, v in r.items() if k != "ref"} for r in raw}
    need(len(raw) == len(costs) == 170, "Team-turn count")
    need(all(re.fullmatch(r"[ABC][1-4]\.[BR][1-9][0-9]*", k) for k in costs), "Turn ID")
    positions = read_csv("positions.csv", "position base_input history_oldest_first")
    histories = {r["position"]: r["history_oldest_first"].split() for r in positions}
    eligible_ids = {k for k in costs if int(k[4:]) > 1}
    need(
        len(positions) == len(histories) == 150 and set(histories) == eligible_ids,
        "Positions",
    )
    need(sum(map(len, histories.values())) == 4282, "Probe count")
    for key, prior in histories.items():
        need(
            len(prior) == len(set(prior)) and key not in prior,
            "Repeated or current turn",
        )
        need(
            all(p in costs and p[3] == key[3] for p in prior),
            "Unknown or opposing turn",
        )
        n = int(key[4:])
        need(
            [p for p in prior if game(p) == game(key)] == [f"{key[:4]}{i}" for i in range(1, n)],
            "Same-game history",
        )
        if n > 2:
            previous = f"{key[:4]}{n - 1}"
            need(prior == histories[previous] + [previous], "Inconsistent history order")

    expected = {
        2048: [121, 24, 152, 385, 3550],
        4096: [150, 394, 1437, 4282, 4282],
        8192: [150, 1036, 3299, 4282, 4282],
        16384: [150, 2146, 4282, 4282, 4282],
        32768: [150, 3909, 4282, 4282, 4282],
        131072: [150, 4282, 4282, 4282, 4282],
        1000000: [150, 4282, 4282, 4282, 4282],
    }
    print("Known-ID reachability across 4,282 probes at 150 positions")
    print("Budget / eligible positions / full / compact / tagged / adaptive")
    for budget, reference in expected.items():
        totals = [0] * 5
        for row in positions:
            prior = histories[row["position"]]
            free = (
                budget
                - RESERVE
                - count(row["base_input"])
                - max(costs[k]["question"] for k in prior)
            )
            totals[0] += free >= 0
            # Longest suffix that fits, including room for any one tagged fetch.
            for i, kind in enumerate(("full", "compact", "tag"), 1):
                size = reserve = 0
                for ref in reversed(prior):
                    size += costs[ref][kind]
                    if kind == "tag":
                        reserve = max(reserve, costs[ref]["compact"])
                    if size + reserve > free:
                        break
                    totals[i] += 1
            # The adaptive directory addresses all prior turns of each included game.
            game_sizes = Counter(map(game, prior))
            directory = {game(k): costs[k]["directory"] for k in prior}
            used = max(costs[k]["field"] for k in prior)
            for gid, card in reversed(directory.items()):
                used += card
                if used > free:
                    break
                totals[4] += game_sizes[gid]
        print(budget, *totals)
        need(totals == reference, f"Coverage changed at {budget}")
    return histories["C2.B11"]


def answer_key(history):
    turns = read_json("turns.json")
    need(len(turns) == 53 and [r["ref"] for r in turns] == history, "Briefing mismatch")
    for r in turns:
        need(set(r) == {"ref", "start", "stops", "tagged_stop"}, "Turn fields")
        need(bool(r["stops"]) is r["tagged_stop"], "Stop tag inconsistent")
        need(
            len(set(r["stops"])) == len(r["stops"]) and set(r["stops"]) <= set(r["start"]),
            "Stopped units",
        )
        for unit, xy in r["start"].items():
            need(
                re.fullmatch(r"blue-[1-5]", unit)
                and len(xy) == 2
                and all(type(n) is int for n in xy),
                "Invalid friendly square",
            )
    truth = {}
    for gid in GAMES:
        seq = [r for r in turns if game(r["ref"]) == gid]
        need(
            [r["ref"] for r in seq] == [f"{gid}.B{i + 1}" for i in range(len(seq))],
            "Missing turn",
        )
        first = next(r for r in seq if r["stops"])
        truth[gid] = {
            "ref": first["ref"],
            "units": {u: first["start"][u] for u in first["stops"]},
        }
    print("First blocked moves", json.dumps(truth, sort_keys=True))
    return truth, [r["ref"] for r in turns if r["stops"] and game(r["ref"]) in GAMES]


def grade(q, history, truth, stops):
    method, visible = q["method"], q["visible"]
    need(
        len(visible) == len(set(visible)) and set(visible) <= set(history),
        "Invalid visible turns",
    )
    if method == "tagged":
        need(q["selection"] == {"refs": visible} and len(visible) <= 3, "Index selection")
    elif method == "movement":
        need(
            q["selection"] == {"view": "collisions"} and visible == stops,
            "Movement coverage",
        )
    else:
        need(
            q["selection"] is None and visible == history[-len(visible) :],
            "History suffix",
        )
        if q["budget"] == LARGE:
            need(visible == history, "Incomplete large-budget history")
    need(set(q["answers"]) == set(GAMES), "Question IDs")
    exact = supported = 0
    for gid, want in truth.items():
        # Compare JSON types as well as values. An omitted unit or extra unit fails.
        if json.dumps(q["answers"][gid], sort_keys=True) != json.dumps(want, sort_keys=True):
            continue
        exact += 1
        start = want["ref"]
        prefix = [f"{gid}.B{i}" for i in range(1, 1 + int(start.split(".B")[1]))]
        if start in visible and (method in LOOKUPS or set(prefix) <= set(visible)):
            supported += 1
        else:
            print(
                "Exact without supporting evidence",
                q["budget"],
                method,
                q["model"],
                gid,
            )
    return supported, exact - supported


def recall(history):
    truth, stops = answer_key(history)
    raw = read_csv("calls.csv", "call model method step game_text input output")
    calls = {count(r["call"]): r for r in raw}
    need(len(raw) == 24 and set(calls) == set(range(1, 25)), "Call IDs")
    questions = read_json("questions.json")
    need(len(questions) == 24, "Condition count")
    usage = Counter()
    records, results = {}, {}
    for q in questions:
        need(
            set(q)
            == {
                "budget",
                "method",
                "model",
                "calls",
                "selection",
                "visible",
                "answers",
            },
            "Condition fields",
        )
        b, m, label = (q[k] for k in ("budget", "method", "model"))
        key = (b, m, label)
        need(
            type(b) is int
            and b in (SMALL, LARGE)
            and m in METHODS
            and label in MODELS
            and key not in results,
            "Condition ID",
        )
        need(
            all(type(c) is int and c in calls for c in q["calls"]),
            "Invalid call reference",
        )
        read = [calls[c] for c in q["calls"]]
        usage.update(q["calls"])
        need(
            [r["step"] for r in read] == (["selection", "answer"] if m in LOOKUPS else ["answer"]),
            "Call steps",
        )
        need(
            all(
                r["model"] == label and r["method"] == m and RESERVE + count(r["game_text"]) <= b
                for r in read
            ),
            "Call assignment or ceiling",
        )
        records[key] = q
        results[key] = [sum(count(c[k]) for c in read) for k in ("game_text", "input", "output")]
        results[key].extend(grade(q, history, truth, stops))
    need(
        all(usage[i] == 1 + int(r["method"] in LOOKUPS) for i, r in calls.items()),
        "Call multiplicity",
    )
    for m in LOOKUPS:
        for label in MODELS:
            q = records[SMALL, m, label]
            need(
                dict(q, budget=LARGE) == records[LARGE, m, label],
                "Reused observations differ",
            )
            print("Same pair of calls at both budgets", m, label, q["calls"])

    expected = {
        SMALL: [
            (1660, 48153, 85, 0, 1),
            (1803, 50419, 135, 3, 0),
            (1560, 126793, 384, 9, 0),
            (822, 93513, 267, 9, 0),
        ],
        LARGE: [
            (39255, 146466, 237, 8, 0),
            (9958, 74128, 237, 8, 0),
            (1560, 126793, 384, 9, 0),
            (822, 93513, 267, 9, 0),
        ],
    }
    print(
        "Budget / method / game text per model / input / output / "
        "supported exact of 9 / unsupported exact of 9"
    )
    totals = {}
    for b in (SMALL, LARGE):
        for m, reference in zip(METHODS, expected[b], strict=True):
            trio = [results[b, m, label] for label in MODELS]
            need(len({r[0] for r in trio}) == 1, "Game text differs across models")
            t = (trio[0][0], *(sum(col) for col in list(zip(*trio, strict=True))[1:]))
            print(b, m, *t)
            need(t == reference, f"Recall changed at {b} {m}")
            totals[b, m] = t
    print(
        "Distinct calls / input / output, counting shared calls once",
        len(calls),
        *(sum(count(c[k]) for c in raw) for k in ("input", "output")),
    )
    f, t = totals[LARGE, "full"], totals[LARGE, "tagged"]
    print(
        f"Tagged vs full at 131,072. Game text {t[0] / f[0] - 1:+.1%}, "
        f"measured input {t[1] / f[1] - 1:+.1%}, output {t[2] - f[2]:+d}."
    )
    print(
        f"Tagged at 2,048 used {t[1] / totals[SMALL, 'full'][1]:.2f} "
        "times the input of clipped history."
    )
    for label in MODELS:
        base = results[LARGE, "full", label][1]
        selection, answer = (
            count(calls[c]["input"]) for c in records[LARGE, "tagged", label]["calls"]
        )
        if label == "Luna":
            need((base, selection, answer) == (48692, 44313, 17100), "Luna breakdown")
        total = selection + answer
        print(
            f"{label} input at 131,072. Full {base:,}, tagged {selection:,} + {answer:,} "
            f"= {total:,} ({total / base - 1:+.1%})."
        )


if __name__ == "__main__":
    recall(coverage())
