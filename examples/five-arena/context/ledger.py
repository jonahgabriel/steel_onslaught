"""Verify native ONEX records and build side-private, point-in-time views."""

import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import arena
import pilot
from human import public_events

SOURCE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("STEEL_MEMORY_DIR", ".onex_state/ledger-memory")).resolve()
CFG = pilot.read(SOURCE / "config.json")
SIDES = ("red", "blue")


def enc(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(x):
    return sha256(enc(x).encode()).hexdigest()


def require(cond, why):
    if not cond:
        raise ValueError(why)


@dataclass(frozen=True)
class Chain:
    id: str
    side: str
    case: str
    turn: int
    batch: int
    parent: str
    sha: str
    raw: dict
    compact: dict
    index: dict

    def fact(self, unit):
        return {
            "ref": self.id,
            "unit": unit,
            "start": self.raw["observation"]["own"][unit]["position"],
        }


def project(g, r, side, body, batch, alias, parent):
    # Allow-list only the actor's original observation and the public resolution.
    own = body["own"]
    choices = {k: r["choices"][k] for k in own}
    result = public_events(r, side, set(body["contacts"]))
    ref = f"{alias}.{side[0].upper()}{r['turn']}"
    data = dict(
        ref=ref,
        observation=body,
        orders=choices,
        paths={k: r["paths"][k] for k in own},
        events=result,
        score=r["after"]["scores"],
    )
    if r["after"]["winner"]:
        data["winner"] = r["after"]["winner"]
    compact = dict(
        ref=ref,
        start={k: v["position"] for k, v in own.items()},
        seen={k: v["position"] for k, v in body["contacts"].items()},
        orders=choices,
        events=result,
        score=data["score"],
    )
    if "winner" in data:
        compact["winner"] = data["winner"]
    tags = sorted(
        {
            ev["kind"]
            for ev in r["events"]
            if ev["kind"] in ("contested", "score")
            or (ev.get("tank_id") in own and ev["kind"] in ("shot", "stop", "destroyed"))
        }
    )
    if body["contacts"]:
        tags.append("contact")
    if any(c["source"] == "Radar" for c in body["contacts"].values()):
        tags.append("radar")
    index = dict(ref=ref, tags=tags or ["quiet"])
    return Chain(
        ref,
        side,
        g["draw"]["id"],
        r["turn"],
        batch,
        parent,
        digest([parent, data]),
        data,
        compact,
        index,
    )


@dataclass
class Lock:
    source: str
    alias: str
    game: dict
    side: str
    turn: int
    prompt: str
    schema: dict
    receipt: dict
    history: tuple

    @property
    def key(self):
        return f"{self.alias}.{self.side[0].upper()}{self.turn}"

    @property
    def name(self):
        kind = "Cloak" if self.game["draw"]["veil"] else "Standard"
        return f"{self.game['draw']['seed']} · {kind} · {self.side.title()} T{self.turn}"

    @property
    def link(self):
        return (
            f"../{self.source}/index.html#game={self.game['draw']['id']}"
            f"&turn={self.turn}&phase=lock&view={self.side}"
        )

    def lookup(self, ref):
        for e in self.history:
            if e.id == ref and e.side == self.side:
                return e
        raise KeyError("Outside this view")

    def scope(self):
        return digest([self.key, self.prompt, [e.sha for e in self.history]])


def load(arch, site):
    past = []
    locks = []
    used = set()
    side_chains = {}
    for batch, (folder, src) in enumerate(
        zip(CFG["sourceBatches"], ["five", "scatter", "wide64"], strict=True)
    ):
        data = pilot.read(site / src / "results.json")
        require(
            (data["protocol"]["sight"], data["protocol"]["target"], data["protocol"]["radarRadius"])
            == (12, 3, 8),
            "Unexpected rules",
        )
        for i, g in enumerate(data["games"], 1):
            name = g["draw"]["id"]
            require(re.fullmatch(r"[a-zA-Z0-9_-]+", name), "Invalid match id")
            alias = f"{chr(65 + batch)}{i}"
            seeds = g["draw"]["seed"]
            start = arena.rules.State.model_validate(g["initial"])
            chains = {s: [] for s in SIDES}
            prev = None
            for n, r in enumerate(g["rounds"], 1):
                require(
                    r["turn"] == start.number == n and r["before"] == start.model_dump(mode="json"),
                    "Discontinuous state",
                )
                p = arena.prepare(start, g["draw"], g["kits"], prev)
                locks_both = {}
                for side in SIDES:
                    text, schema = arena.brief(
                        start, g["draw"], g["kits"], side, p[1][side], p[0], p[2][side]
                    )
                    root = arch / folder / "private" / name / f"round-{n:02}-{side}"
                    saved = pilot.read(root / "accepted.json")
                    rid = pilot.receipt_id(r["calls"][side])
                    rec = pilot.accepted(root / "store/runs" / rid, text, schema)
                    require(saved == rec and rid not in used, "Receipt mismatch")
                    used.add(rid)
                    locks_both[side] = rec["answer"]
                    prefix = [
                        e
                        for b, seed, group in past
                        if b < batch and seed != seeds
                        for e in group[side]
                    ]
                    history = tuple(prefix + chains[side])
                    locks.append(Lock(src, alias, g, side, n, text, schema, rec, history))
                    body = json.loads(text.split("\n", 1)[1])
                    parent = chains[side][-1].sha if chains[side] else digest([name, side, "start"])
                    chains[side].append(project(g, r, side, body, batch, alias, parent))
                start, row = arena.advance(start, g["draw"], g["kits"], p, locks_both)
                require(row == {k: v for k, v in r.items() if k != "calls"}, "Corrupt round")
                prev = row
            side_chains[alias] = chains
            if start.winner:
                past.append((batch, seeds, chains))
    require(len(locks) == len(used), "Reused decisions")
    return locks, side_chains
