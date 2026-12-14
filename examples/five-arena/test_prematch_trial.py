"""Run both seeded cases through synthetic ONEX receipts, then reopen them offline."""

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import draft
import pilot
import prematch
import pytest
import survey
import trial
from test_trial import make_delegate

pytestmark = pytest.mark.unit
ENTRANTS = {
    side: {
        "id": f"entrant-{side}-91",
        "items": [
            {"kind": "lesson", "source": f"practice-{side}", "text": f"unique {side} marker"}
        ],
    }
    for side in draft.SIDES
}


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    original = draft.CFG.copy()
    # make_delegate also forbids subprocesses outside the synthetic dispatch block.
    delegate = make_delegate(tmp_path, monkeypatch)
    league = tmp_path / "silver.json"
    entrants = tmp_path / "entrants.json"
    pilot.write(league, {"id": "silver", "maxBytes": 4096, "allow": ["lesson"]})
    pilot.write(entrants, ENTRANTS)
    yield {"memory_league": league, "entrants": entrants}, delegate
    draft.CFG.clear()
    draft.CFG.update(original)


def assert_public(folder, report, digests):
    texts = [
        json.dumps(report),
        (folder.parent / "league.json").read_text(),
        (folder / "results.json").read_text(),
        (folder / "index.html").read_text(),
    ]
    for text in texts:
        assert "promptSha256" not in text
        assert all("tokens" not in r for r in report["receipts"])
        assert all(digest not in text for digest in digests)
        for entrant in ENTRANTS.values():
            item = entrant["items"][0]
            assert entrant["id"] not in text
            assert item["text"] not in text
            assert item["source"] not in text


@pytest.fixture
def played(tmp_path, monkeypatch, inputs):
    paths, delegate = inputs
    out = tmp_path / "trial"
    calls = []
    digests = set()

    def inspect_call(args, **kwargs):
        stage = Path(args[args.index("--state-root") + 1]).parent
        case = stage.parent.name
        side = stage.name.rsplit("-", 1)[1]
        memory = out / "private" / "memory" / case
        if stage.name.startswith("shop-"):
            # Neither player can wait for the other purchase before freezing its notes.
            for seat in draft.SIDES:
                chain = pilot.read(memory / f"{seat}.json")
                assert chain[0]["entrant"] == ENTRANTS[seat]["id"]
                assert chain[1]["item"] == ENTRANTS[seat]["items"][0]
                assert chain[-1]["event"] == "memory_sealed"
        seal = pilot.read(memory / f"{side}.json")[-1]
        binding = pilot.read(stage / "memory.json")
        assert binding["event"] == "input_bound"
        assert binding["parent"] == seal["sha256"]
        prompt = kwargs["input"]
        prefix = prompt.encode()[: seal["bytes"]]
        assert sha256(prefix).hexdigest() == seal["prefixSha256"]
        own, rival = ENTRANTS[side], ENTRANTS[draft.other(side)]
        assert own["items"][0]["text"] in prefix.decode()
        assert rival["items"][0]["text"] not in prompt
        assert rival["items"][0]["source"] not in prompt
        assert rival["id"] not in prompt
        calls.append((case, stage.name))
        digests.add(sha256(prompt.encode()).hexdigest())
        return delegate(args, **kwargs)

    with monkeypatch.context() as dispatch:
        dispatch.setattr(pilot.subprocess, "run", inspect_call)
        report = trial.run(out, [42], live=True, **paths)
    expected = Counter()
    for draw, side in draft.jobs():
        expected[draw["id"], f"shop-{side}"] += 1
        for number in range(1, draft.CFG["roundLimit"] + 1):
            expected[draw["id"], f"round-{number:02}-{side}"] += 1
    assert Counter(calls) == expected
    for path in paths.values():
        path.rename(path.with_suffix(".withheld"))
    return out, report, digests


def test_private_prompts_and_offline_public_reconstruction(played):
    out, report, digests = played
    assert_public(out / "replay", report, digests)
    commitment = report["protocol"]["memory"]["commitment"]
    assert trial.run(out, expected_commitment=commitment) == report
    with pytest.raises(ValueError, match="referee"):
        trial.run(out, expected_commitment="wrong")
    snapshot = trial.run(out, snapshot=True)
    assert snapshot["receipts"] == report["receipts"]
    assert_public(out / "snapshot", snapshot, digests)

    # Require replay to authenticate actual ONEX prompt bytes even after public export.
    receipt = report["receipts"][0]
    stage = out / "private" / receipt["case"] / receipt["stage"]
    path = stage / "store" / "runs" / receipt["runId"] / "receipt.json"
    native = pilot.read(path)
    native["receipt"]["result"]["terminal_payload"]["payload"]["prompt_text"] = "different"
    pilot.write(path, native)
    with pytest.raises(ValueError, match="Receipt prompt mismatch"):
        trial.run(out)


def test_private_audit_returns_only_the_requested_seat_in_play_order(played):
    out, report, _ = played
    private = out / "private"
    case = "s42-plain"
    audit = prematch.audit(private, report, case, "red")
    assert [e["item"] for e in audit["events"] if "item" in e] == ENTRANTS["red"]["items"]
    assert ENTRANTS["blue"]["id"] not in json.dumps(audit)
    assert ENTRANTS["blue"]["items"][0]["text"] not in json.dumps(audit)
    stages = ["shop-red"] + [f"round-{n:02}-red" for n in range(1, draft.CFG["roundLimit"] + 1)]
    for stage, actual in zip(stages, audit["inputs"], strict=True):
        saved = pilot.read(private / case / stage / "input.json")
        assert actual["prompt"] == saved["prompt"]
        assert actual["schema"] == saved["schema"]


def test_damaged_and_missing_seal_block_offline_replay_and_snapshot(played):
    out, _, _ = played
    seal = out / "private" / "memory" / "s42-plain" / "blue.json"
    original = seal.read_text()
    assert "unique blue marker" in original
    seal.write_text(original.replace("unique blue marker", "altered blue marker"))
    for snapshot in (False, True):
        with pytest.raises(ValueError):
            trial.run(out, snapshot=snapshot)
    seal.rename(seal.with_suffix(".withheld"))
    for snapshot in (False, True):
        with pytest.raises((ValueError, FileNotFoundError)):
            trial.run(out, snapshot=snapshot)


@pytest.mark.parametrize(
    "invalid", [{"kind": "orders"}, {"text": "é" * 2049}], ids=["kind", "utf8"]
)
def test_invalid_second_entry_stops_both_shops_before_dispatch(tmp_path, inputs, invalid):
    paths, _ = inputs
    entrants = pilot.read(paths["entrants"])
    entrants["blue"]["items"][0].update(invalid)
    pilot.write(paths["entrants"], entrants)
    with pytest.raises(ValueError):
        trial.run(tmp_path / "trial", [42], live=True, **paths)


def test_memory_cannot_reuse_purchases(tmp_path, inputs):
    paths, _ = inputs
    with pytest.raises(ValueError, match="fresh purchases"):
        trial.run(
            tmp_path / "trial",
            [42],
            live=True,
            terrain="scatter",
            map_seed=18,
            reuse_shops=tmp_path / "classic",
            **paths,
        )


def test_no_memory_is_an_explicit_empty_chain(tmp_path, inputs):
    paths, _ = inputs
    pilot.write(paths["memory_league"], dict(id="cold", maxBytes=0, allow=[]))
    empty = {s: dict(id=s, items=[]) for s in draft.SIDES}
    pilot.write(paths["entrants"], empty)
    out = tmp_path / "cold"
    gate = trial.prepare(out, [42], True, **paths)
    assert gate.bind("s42-veil", "shop-red", "menu", {}, True) == "menu"
    chain = pilot.read(out / "private/memory/s42-veil/red.json")
    assert [r["event"] for r in chain] == ["entrant_registered", "memory_sealed"]
    assert chain[-1]["bytes"] == chain[-1]["count"] == 0
    assert chain[-1]["parent"] == chain[0]["sha256"]
    pilot.write(paths["entrants"], ENTRANTS)
    with pytest.raises(ValueError, match="not allowed"):
        trial.prepare(tmp_path / "covert", [42], True, **paths)


def test_event_order_bytes_and_resume_come_from_the_sealed_registration(tmp_path, inputs):
    paths, _ = inputs
    out = tmp_path / "league"
    team = pilot.read(paths["entrants"])
    team["blue"]["items"].append(dict(kind="lesson", source="game-2", text="見えない"))
    pilot.write(paths["entrants"], team)
    gate = trial.prepare(out, [42], True, **paths)
    original = gate.bind("s42-plain", "shop-blue", "start", {}, True)
    assert original.index("blue marker") < original.index("見えない") < original.index("start")
    proof = out / "private/s42-plain/shop-blue/memory.json"
    seal = out / "private/memory/s42-plain/blue.json"
    assert pilot.read(proof)["parent"] == pilot.read(seal)[-1]["sha256"]
    assert pilot.read(seal)[-1]["bytes"] == len(original.removesuffix("start").encode())
    resumed = trial.prepare(out, None, False)
    assert resumed.bind("s42-plain", "shop-blue", "start", {}) == original
    with pytest.raises(ValueError, match="Changed evidence"):
        resumed.bind("s42-plain", "shop-blue", "extra data", {})
    team["blue"]["items"].reverse()
    pilot.write(paths["entrants"], team)
    with pytest.raises(ValueError, match="Changed starting memory"):
        trial.prepare(out, None, True, **paths)
    proof.rename(proof.with_suffix(".missing"))
    with pytest.raises(ValueError, match="Changed evidence"):
        resumed.bind("s42-plain", "shop-blue", "start", {}, True)
    reg = out / "private/memory/registration.json"
    damaged = pilot.read(reg)
    damaged["entrants"] = team
    pilot.write(reg, damaged)
    with pytest.raises(ValueError, match="commitment"):
        trial.prepare(out, None, False)


def test_public_and_private_inputs_cannot_share_an_export_directory(tmp_path, inputs):
    paths, _ = inputs
    public = tmp_path / "trial" / "snapshot"
    public.mkdir(parents=True)
    paths["entrants"] = paths["entrants"].rename(public / "notes.json")
    with pytest.raises(ValueError, match="private declarations"):
        trial.prepare(public.parent, [42], True, **paths)


def test_terrain_comparison_detects_a_different_memory_condition(played, inputs, tmp_path):
    baseline, _, _ = played
    paths, _ = inputs
    for path in paths.values():
        path.with_suffix(".withheld").rename(path)
    pilot.write(paths["entrants"], dict(red=ENTRANTS["blue"], blue=ENTRANTS["red"]))
    variant = tmp_path / "terrain"
    trial.prepare(variant, [42], True, terrain="scatter", map_seed=18, **paths)
    with pytest.raises(ValueError, match="identical starting memory"):
        survey.from_runs([baseline, variant], 42)
