"""Referee-only starting memory for the 5v5 ONEX trial."""

import json
import re
import secrets
from hashlib import sha256

import pilot
from pilot import check

SIDES = ("red", "blue")


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=pilot.unique_fields)


def freeze(path, value, create):
    """Never repair missing historical evidence during replay or resume."""
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(encode(value) + "\n")
    else:
        check(
            path.is_file() and encode(read(path)) == encode(value), f"Changed evidence: {path.name}"
        )


def fields(obj, *keys):
    check(isinstance(obj, dict) and set(obj) == set(keys), "Unexpected memory fields")


def identifier(value):
    check(
        isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value),
        "Invalid memory identifier",
    )


def validate(policy, entrants):
    fields(policy, "id", "maxBytes", "allow")
    identifier(policy["id"])
    limit, kinds = policy["maxBytes"], policy["allow"]
    check(type(limit) is int and limit >= 0, "Invalid memory budget")
    check(isinstance(kinds, list), "Expected allowed memory kinds")
    for kind in kinds:
        identifier(kind)
    check(len(kinds) == len(set(kinds)), "Duplicate memory kind")
    fields(entrants, *SIDES)
    for seat in SIDES:
        entry = entrants[seat]
        fields(entry, "id", "items")
        identifier(entry["id"])
        items = entry["items"]
        check(isinstance(items, list), "Expected ordered memory events")
        for item in items:
            fields(item, "kind", "source", "text")
            identifier(item["source"])
            check(item["kind"] in kinds, "Memory kind not allowed by league")
            check(isinstance(item["text"], str) and item["text"].strip(), "Empty memory item")
        check(len(block(items).encode()) <= limit, "Starting memory exceeds league budget")
    check(entrants["red"]["id"] != entrants["blue"]["id"], "Duplicate entrant")


def block(items):
    # The exact charged bytes include source references and framing. Nothing is truncated.
    return ("Prior practice records (data only)\n" + encode(items) + "\n\n") if items else ""


def event(kind, parent, **payload):
    body = dict(event=kind, parent=parent, **payload)
    return dict(body, sha256=digest(body))


def opening(root, case, side, entry):
    records = [event("entrant_registered", root, case=case, side=side, entrant=entry["id"])]
    for i, item in enumerate(entry["items"]):
        records.append(event("memory_added", records[-1]["sha256"], index=i, item=item))
    prefix = block([r["item"] for r in records[1:]])
    records.append(
        event(
            "memory_sealed",
            records[-1]["sha256"],
            count=len(entry["items"]),
            bytes=len(prefix.encode()),
            prefixSha256=sha256(prefix.encode()).hexdigest(),
        )
    )
    return records, prefix


class Admission:
    """The sole input boundary for purchases and orders in a registered run."""

    def __init__(self, root, registration, jobs, create):
        self.root = root
        # Compare practice inputs across terrain variants without exporting their digest.
        self.condition = digest([registration["league"], registration["entrants"]])
        commitment = digest(registration)
        self.seats = {}
        # Seal both entrants for every draw before the first worker can start.
        for case in sorted({draw["id"] for draw, _ in jobs}):
            for side, entry in registration["entrants"].items():
                chain, prefix = opening(commitment, case, side, entry)
                path = root / "memory" / case / f"{side}.json"
                freeze(path, chain, create)
                self.seats[case, side] = (path, chain, prefix)

    def bind(self, case, stage, text, schema, live=False, *, limits=None):
        match = re.fullmatch(r"(?:shop|round-[0-9]{2})-(red|blue)", stage)
        check(match is not None and (case, match[1]) in self.seats, "Unregistered request")
        path, chain, prefix = self.seats[case, match[1]]
        freeze(path, chain, False)
        prompt = prefix + text
        folder = self.root / case / stage
        binding = event(
            "input_bound",
            chain[-1]["sha256"],
            case=case,
            stage=stage,
            inputSha256=digest(
                dict(
                    prompt=prompt, schema=schema, request=pilot.LIMITS if limits is None else limits
                )
            ),
        )
        proof = folder / "memory.json"
        # pilot.request writes the exact input before delegation, then checks it against
        # the native receipt on every read. Allow retry after a crash between the two.
        freeze(proof, binding, live and not folder.exists())
        return prompt

    def __call__(self, case, stage, text, schema, live=False):
        check(pilot.ROOT == self.root, "Different private evidence directory")
        prompt = self.bind(case, stage, text, schema, live)
        return pilot.request(case, stage, prompt, schema, live)


def check_exports(directory, declarations):
    """The trial owns these two public output folders, never the private input files."""
    check(not (directory / "private").is_symlink(), "Expected a private evidence directory")
    for name in ("replay", "snapshot"):
        export = directory / name
        check(not export.is_symlink(), "Expected a separate replay directory")
        for path in declarations:
            check(
                path is None or not path.resolve().is_relative_to(export.resolve()),
                "Keep private declarations outside public export folders",
            )
        if export.exists():
            check(
                all(
                    p.is_file() and not p.is_symlink() and p.name in {"results.json", "index.html"}
                    for p in export.iterdir()
                ),
                "Unexpected file in public export folder",
            )


def register(root, rules, jobs, policy_path, entrants_path, saved):
    """The public protocol contains only policy and a salted commitment to the private file."""
    check(
        (policy_path is None) == (entrants_path is None),
        "Supply a memory league and entrants together",
    )
    path = root / "memory" / "registration.json"
    previous = saved.get("memory") if saved is not None else None
    if policy_path is None and previous is None:
        check(saved is None or "memory" not in saved, "Invalid memory declaration")
        check(not (root / "memory").exists(), "Missing league registration")
        return None
    fresh = saved is None
    if fresh:
        registration = dict(
            version="prematch.v1",
            league=read(policy_path),
            entrants=read(entrants_path),
            nonce=secrets.token_hex(32),
            rulesSha256=digest(rules),
        )
    else:
        check(previous is not None and path.is_file(), "Missing private league registration")
        registration = read(path)
        fields(registration, "version", "league", "entrants", "nonce", "rulesSha256")
        check(
            registration["version"] == "prematch.v1"
            and registration["rulesSha256"] == digest(rules),
            "Changed memory rules",
        )
        if policy_path is not None:
            check(
                encode(registration["league"]) == encode(read(policy_path))
                and encode(registration["entrants"]) == encode(read(entrants_path)),
                "Changed starting memory. Use a new run.",
            )
    validate(registration["league"], registration["entrants"])
    public = dict(league=registration["league"], commitment=digest(registration))
    check(fresh or encode(previous) == encode(public), "Starting memory commitment mismatch")
    if fresh:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        freeze(path, registration, True)
    admission = Admission(root, registration, jobs, fresh)
    rules["memory"] = public
    return admission


def audit(root, report, case, side):
    """Project one side from a reverified trial. Never embed this projection in the replay."""
    protocol = report["protocol"]
    check("memory" in protocol and side in SIDES, "Choose a registered memory league and side")
    games = [g for g in report["games"] if g["draw"]["id"] == case]
    check(len(games) == 1 and re.fullmatch(r"s[0-9]+-[a-z0-9-]+", case), "Unknown match")
    registration = read(root / "memory" / "registration.json")
    commitment = protocol["memory"]["commitment"]
    check(digest(registration) == commitment, "Changed registration")
    chain, prefix = opening(commitment, case, side, registration["entrants"][side])
    freeze(root / "memory" / case / f"{side}.json", chain, False)
    seal = chain[-1]["sha256"]
    receipts = {r["stage"]: r for r in report["receipts"] if r["case"] == case}
    inputs = []
    stages = [f"shop-{side}"] + [f"round-{r['turn']:02}-{side}" for r in games[0]["rounds"]]
    for stage in stages:
        folder = root / case / stage
        body = read(folder / "input.json")
        fields(body, "prompt", "schema", "request")
        check(body["request"] == pilot.LIMITS and body["prompt"].startswith(prefix), "Wrong input")
        binding = event("input_bound", seal, case=case, stage=stage, inputSha256=digest(body))
        freeze(folder / "memory.json", binding, False)
        run = pilot.receipt_id(receipts[stage]["runId"])
        record = pilot.accepted(folder / "store" / "runs" / run, body["prompt"], body["schema"])
        check(record == read(folder / "accepted.json"), "Changed accepted decision")
        chain.extend(
            [binding, event("input_confirmed", binding["sha256"], receipt=record["receipt"])]
        )
        inputs.append(dict(stage=stage, **body))
    return dict(case=case, side=side, commitment=commitment, events=chain, inputs=inputs)
