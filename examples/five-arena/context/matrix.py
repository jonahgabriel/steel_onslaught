"""Measure addressable evidence. The lookup knows the reference but never the answer."""

import json
import sys
from pathlib import Path
from statistics import median

from ledger import CFG, ROOT, enc, load, pilot, require
from run_choice import cost


def project_views(locks):
    texts = {}
    for lock in locks:
        for e in lock.history:
            if e.sha in texts:
                continue
            unit = min(e.raw["observation"]["own"])
            texts[e.sha] = {
                "Full": e.raw,
                "Compressed": e.compact,
                "Indexed": e.index,
                "Adaptive": e.fact(unit),
                "unit": unit,
                "question": f"Where did {unit} start the turn recorded by {e.id}?",
            }
    for v in texts.values():
        v["cost"] = {m: cost(enc(v[m]) + "\n") for m in CFG["strategies"]}
    return texts


def groups(history):
    summaries = {}
    for e in history:
        k = e.id.split(".")[0]
        summaries[k] = {
            "game": k,
            "side": e.side,
            "through": e.turn,
            "result": e.raw.get("winner", "open"),
        }
    return summaries


def populate(lock, texts, w, mode):
    # Input to the original pilot already includes the rule and schema envelope.
    # Each extra projection line has an independent reference token count.
    base = lock.receipt["tokens"]["input"]
    ceiling = w - CFG["reserve"]
    question = max(cost(texts[e.sha]["question"] + "\n") for e in lock.history)
    room = ceiling - base - question
    left = room
    recs = []
    if mode == "Adaptive":
        # Directory of matches by ID and length. A direct lookup returns just one field.
        listing = groups(lock.history)
        reserve = max(texts[e.sha]["cost"][mode] for e in lock.history)
        for name, card in reversed(list(listing.items())):
            n = cost(enc(card) + "\n")
            if left < n + reserve:
                break
            left -= n
            recs.extend(e for e in reversed(lock.history) if e.id.split(".")[0] == name)
    else:
        # A fixed catalogue is built before any question, with room for a fetch.
        peak = 0
        for e in reversed(lock.history):
            need = texts[e.sha]["cost"][mode]
            if mode == "Indexed":
                peak = max(peak, texts[e.sha]["cost"]["Compressed"])
            if left < need + peak:
                break
            left -= need
            recs.append(e)
    return dict(
        base=base,
        eligible=room >= 0,
        refs=[e.id for e in reversed(recs)],
        used=base + question + room - left,
    )


def query(lock, texts, pack, e, mode, w):
    found = e.id in pack["refs"]
    used = pack["used"]
    pull = False
    code = mode
    if found:
        require(lock.lookup(e.id) == e, "Wrong scope")
        if mode in ("Indexed", "Adaptive"):
            code = "Compressed" if mode == "Indexed" else "Adaptive"
            used += texts[e.sha]["cost"][code]
            pull = True
        doc = texts[e.sha][code]
        unit = texts[e.sha]["unit"]
        val = (
            doc["observation"]["own"][unit]["position"]
            if code == "Full"
            else doc["start"][unit]
            if code == "Compressed"
            else doc["start"]
        )
        require(val == e.fact(unit)["start"] and used + CFG["reserve"] <= w, "Bad answer or budget")
    return found, used, pull, code


def build(locks, chains):
    scope = [lock for lock in locks if lock.turn > 1]
    texts = project_views(scope)
    samples = []
    rows = []
    for lock in scope:
        if lock.key in ["C1.R12", "C2.B11", "A1.B6", "A1.B8", "B1.R7", "C3.B9"]:
            src = (
                lock.history[0]
                if lock.key in ("A1.B6", "A1.B8", "C1.R12")
                else next(
                    e
                    for e in lock.history
                    if e.case == lock.game["draw"]["id"] and e.turn == max(1, lock.turn - 2)
                )
            )
            v = texts[src.sha]
            answer = src.fact(v["unit"])["start"]
            samples.append(
                dict(
                    id=lock.key,
                    name=lock.source + " · " + lock.name,
                    link=lock.link,
                    question=v["question"],
                    answer=f"({answer[0]}, {answer[1]})",
                    ref=src.id,
                    cells=[],
                )
            )
    samples.sort(key=lambda s: s["id"] != "C1.R12")
    for w in CFG["windows"]:
        for mode in CFG["strategies"]:
            covered = total = eligible = fetches = 0
            costs = []
            for lock in scope:
                pack = populate(lock, texts, w, mode)
                eligible += int(pack["eligible"])
                for e in lock.history:
                    found, used, pull, code = query(lock, texts, pack, e, mode, w)
                    total += 1
                    if found:
                        covered += 1
                        costs.append(used)
                        fetches += int(pull)
                    for sample in samples:
                        if lock.key != sample["id"] or e.id != sample["ref"]:
                            continue
                        note = (
                            "This chain fell outside the retained history."
                            if pack["eligible"]
                            else "The current request and reserve already exceed this window."
                        )
                        sample["cells"].append(
                            dict(
                                window=w,
                                strategy=mode,
                                tokens=used if pack["eligible"] else None,
                                refs=pack["refs"],
                                fetches=[e.id] if pull else [],
                                found=found,
                                excerpt=json.dumps(texts[e.sha][code], indent=2, ensure_ascii=False)
                                if found
                                else note,
                            )
                        )
            rows.append(
                dict(
                    window=w,
                    strategy=mode,
                    eligible=eligible,
                    covered=covered,
                    total=total,
                    median=round(median(costs)) if costs else 0,
                    fetches=fetches,
                )
            )
            print(
                mode,
                w,
                eligible,
                covered,
                total,
                round(100 * covered / total, 1),
                rows[-1]["median"],
                flush=True,
            )
    return dict(
        title="Ledger memory",
        sourceCount=len(chains),
        locks=len(locks),
        cases=len(scope),
        windows=CFG["windows"],
        strategies=CFG["strategies"],
        samples=samples,
        rows=rows,
        live=[],
        summary=(
            "How much can a captain recover before the next order? Explore 5v5"
            " game history at seven input budgets, then compare the choices "
            "made in the same position."
        ),
        methods=(
            "Each question asks for one friendly starting position from a "
            "known past turn. One question per available turn per decision "
            "gives more weight to long histories. Full keeps recent team "
            "records, including menus and routes. Compressed keeps positions, "
            "orders and public results. Indexed keeps turn references and "
            "tags, then loads a compact record. Adaptive keeps a game "
            "directory and fetches just the requested field. The latter two "
            "measure ideal retrieval with a known address.\n\nSizing uses the "
            "original ONEX input count, the Qwen3 tokenizer for question and "
            "memory estimates, and 240 tokens reserved for the answer. Each "
            "run gets the same team's earlier turns and completed matches from"
            " earlier batches with different squad seeds. No future turns, "
            "hidden opponents or other teams' orders. The 64 by 64 matches are"
            " partial. Larger windows estimate capacity."
        ),
        liveNote="Only model calls with a validated answer and a receipt are included.",
    )


if __name__ == "__main__":
    locks, chains = load(*map(Path, sys.argv[1:3]))
    report = build(locks, chains)
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    pilot.write(ROOT / "matrix.json", report)
    pilot.write(
        ROOT / "scopes.json",
        {
            lock.key: dict(
                scope=lock.scope(),
                history=[e.sha for e in lock.history],
                run=lock.receipt["receipt"]["runId"],
            )
            for lock in locks
        },
    )
    pilot.write(
        ROOT / "chains.json",
        {e.sha: vars(e) for group in chains.values() for seq in group.values() for e in seq},
    )
