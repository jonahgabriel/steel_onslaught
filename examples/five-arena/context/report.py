"""Only publish public gameplay facts and usage counts. Never copy native traces to the site."""

import argparse
from pathlib import Path

import matrix
import recall
from ledger import CFG, ROOT, SOURCE, enc, load, pilot, require
from run_choice import MODEL, choose

names = MODEL
test_windows = {
    "luna": CFG["windows"],
    "terra": [2048, 32768, 131072],
    "astra": [2048, 32768, 131072],
}


def grounded(x, key):
    first = x["expected"][key]["ref"]
    if first not in x["shown"]:
        return False
    if x["strategy"] == "Indexed":
        return first in x["selection"]["refs"]
    if x["strategy"] == "Adaptive":
        return x["selection"]["view"] == "collisions"
    return all(f"{key}.B{i}" in x["shown"] for i in range(1, int(first.split(".B")[1]) + 1))


def grade(x):
    facts = {}
    for k, truth in x["expected"].items():
        a = x["answer"][k]
        ok = grounded(x, k)
        status = (
            ("exact" if a == truth else "missing" if a is None else "incorrect")
            if ok
            else ("abstained" if a is None else "unsupported")
        )
        facts[k] = dict(expected=truth, answer=a, status=status)
    return dict(
        facts=facts,
        raw=x["score"],
        score=sum(z["status"] == "exact" for z in facts.values()),
        possible=sum(grounded(x, k) for k in facts),
        shown=len(x["shown"]),
        selection=x["selection"],
    )


def verify_trial(locks, model, folder, x):
    mode = x["strategy"]
    window = x["window"]
    require(mode in CFG["strategies"] + ["Cold"], "Unknown strategy")
    if folder == "recall":
        require(window in test_windows[model] and mode != "Cold", "Unexpected recall arm")
        verified = recall.run(locks["C2.B11"], model, mode, window, False)
    else:
        lock = locks[folder]
        require(
            [lock.game["draw"]["id"], lock.turn, lock.side] in CFG["liveCases"], "Unexpected fork"
        )
        require(
            model == "luna" and window in ([2048] if mode == "Cold" else [2048, 8192]),
            "Unexpected decision arm",
        )
        verified = choose(lock, mode, window, model, False)
    require(verified == x, "Stored trial differs from independent replay")
    return verified


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("archive", type=Path)
    ap.add_argument("site", type=Path)
    a = ap.parse_args()
    locks, chains = load(a.archive, a.site)
    data = matrix.build(locks, chains)
    lookup = {lock.key: lock for lock in locks}
    data["summary"] = (
        "Can a small briefing recover what happened several games ago? "
        "Compare three models on the same ledger, then see whether memory "
        "changed a move."
    )
    data["replays"] = {}
    for k, answer in recall.truth(lookup["C2.B11"]).items():
        data["replays"][k] = lookup[answer["ref"]].link.replace("phase=lock", "phase=move")
    data["recall"] = []
    seen = {}
    index = {}
    for model, modelid in names.items():
        root = ROOT / "live" / model
        for f in sorted(root.glob("*/*.json")):
            x = verify_trial(lookup, model, f.parent.name, pilot.read(f))
            require(f.stem == f"{x['strategy']}-{x['window']}", "Unexpected trial file")
            require(x["model"] == modelid, "Model mismatch")
            calls = x["calls"]
            for c in calls:
                require(
                    c["gameTokens"] + CFG["reserve"] <= x["window"] and c["model"] == modelid,
                    "Invalid budget or model",
                )
                if c["id"] in seen:
                    require(seen[c["id"]] == c, "Call changed")
                seen[c["id"]] = c
                index.setdefault(c["id"], len(index) + 1)
            block = dict(
                model=model.title(),
                strategy=x["strategy"],
                window=x["window"],
                callKeys=[index[c["id"]] for c in calls],
                **{k: sum(c[k] for c in calls) for k in ("tokens", "gameTokens", "out", "ms")},
                steps=[c["gameTokens"] for c in calls],
            )
            if f.parent.name == "recall":
                data["recall"].append(dict(**block, **grade(x)))
            else:
                y = x["score"]["rollout"]["candidate"]
                step = x["score"]["candidate"]
                end = f"{y['result'].title()} on T{y['turn']} · {y['reason'].replace('_', ' ')}"
                result = f"Points +{step['own_points']} / +{step['enemy_points']} · {end}"
                data["live"].append(
                    dict(
                        **block,
                        case=x["case"],
                        name=x["name"],
                        link=x["link"],
                        answer=x["answer"],
                        fetch=x["fetches"],
                        shown=len(x["shown"]),
                        result=result,
                        turn=step,
                        finish=y,
                    )
                )
    require(len(data["live"]) == 36, "Incomplete pilot trials")
    expected = {
        (model.title(), m, w)
        for model, ws in test_windows.items()
        for w in ws
        for m in CFG["strategies"]
    }
    require(
        {(z["model"], z["strategy"], z["window"]) for z in data["recall"]} == expected
        and len(expected) == len(data["recall"]),
        "Incomplete model comparison",
    )
    for model in names:
        for w in test_windows[model]:
            print(
                model,
                w,
                {
                    z["strategy"]: (z["score"], z["possible"])
                    for z in data["recall"]
                    if z["model"] == model.title() and z["window"] == w
                },
            )
    native = list((ROOT / "live").rglob("receipt.json"))
    require(
        len(native) == len(seen) and {f.parent.name for f in native} == set(seen),
        "Unpaired delegated calls",
    )
    data["usage"] = {
        "count": len(seen),
        "emitted": sum(c["published"] for c in seen.values()),
        **{k: sum(c[k] for c in seen.values()) for k in ("tokens", "out", "gameTokens", "ms")},
    }
    data["models"] = {m.title(): n for m, n in names.items()}
    print(data["usage"])
    data["live"].sort(
        key=lambda r: (r["case"], ["Cold", *CFG["strategies"]].index(r["strategy"]), r["window"])
    )
    data["liveNote"] = (
        "Luna tried four late positions from two matches. Three were consecutive turns in "
        "one match, each reset to its recorded start. Each fork keeps the opponent's original "
        "simultaneous order. Both teams then use the same scripted policy. Links show the "
        "original game before the choice. Four positions are too few to estimate win rates."
    )
    dest = a.site / "context"
    dest.mkdir(parents=True, exist_ok=True)
    template = (SOURCE / "context.in").read_text()
    require(template.count("/*REPORT*/") == 1, "No single data slot")
    output = enc(data).replace("<", r"\u003c")
    require(
        all(
            term not in output
            for term in (
                "run_id",
                "/private/",
                "prompt.txt",
                "correlation_id",
                str(Path.home()),
                "event_request.json",
            )
        ),
        "Remove private data",
    )
    for name, text in [
        ("results.json", output),
        ("index.html", template.replace("/*REPORT*/", output)),
    ]:
        temp = dest / ("." + name + ".part")
        temp.write_text(text)
        temp.replace(dest / name)


if __name__ == "__main__":
    main()
