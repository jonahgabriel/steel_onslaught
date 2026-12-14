"""Offline scope, provenance, and selector tests on the archived decisions."""

import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import ledger
import pytest
import recall


def _hash(value):
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


@pytest.fixture(scope="module")
def corpus():
    return ledger.load(Path(os.environ["STEEL_ARCH"]), Path(os.environ["STEEL_SITE"]))


@pytest.fixture(scope="module")
def question(corpus):
    locks, _ = corpus
    return next(lock for lock in locks if lock.key == "C2.B11")


def test_time_team_and_batch_visibility(corpus):
    locks, groups = corpus
    games = {lock.alias: lock.game for lock in locks}
    batch = {lock.alias: ("five", "scatter", "wide64").index(lock.source) for lock in locks}
    all_records = {
        entry.id: entry for group in groups.values() for seq in group.values() for entry in seq
    }
    assert len(all_records) == len(locks) == len({lock.key for lock in locks})
    assert len({lock.receipt["receipt"]["runId"] for lock in locks}) == len(locks)
    assert any(not game["rounds"][-1]["after"]["winner"] for game in games.values())
    excluded_same_seed = False
    for lock in locks:
        expected = []
        for alias, game in games.items():
            if alias == lock.alias:
                expected.extend(groups[alias][lock.side][: lock.turn - 1])
            elif batch[alias] < batch[lock.alias] and game["rounds"][-1]["after"]["winner"]:
                if game["draw"]["seed"] == lock.game["draw"]["seed"]:
                    excluded_same_seed = True
                else:
                    expected.extend(groups[alias][lock.side])
        assert lock.history == tuple(expected)
        for entry in expected:
            assert entry.side == lock.side and lock.lookup(entry.id) is entry
        denied = all_records.keys() - {e.id for e in expected}
        assert lock.key in denied
        for key in denied:
            with pytest.raises(KeyError):
                lock.lookup(key)
    assert excluded_same_seed


def test_provenance_and_compact_fidelity(corpus):
    locks, groups = corpus
    for lock in locks:
        history = groups[lock.alias][lock.side]
        entry = history[lock.turn - 1]
        prior = (
            history[lock.turn - 2].sha
            if lock.turn > 1
            else _hash([lock.game["draw"]["id"], lock.side, "start"])
        )
        assert entry.id == lock.key
        assert entry.parent == prior and entry.sha == _hash([prior, entry.raw])
        assert entry.case == lock.game["draw"]["id"]
        assert entry.turn == lock.turn
        assert entry.batch == ("five", "scatter", "wide64").index(lock.source)
        assert lock.scope() == _hash([lock.key, lock.prompt, [e.sha for e in lock.history]])
        assert replace(lock, prompt=lock.prompt + " ").scope() != lock.scope()
        if lock.history:
            assert replace(lock, history=lock.history[:-1]).scope() != lock.scope()
        raw, compact = entry.raw, entry.compact
        obs = json.loads(lock.prompt.split("\n", 1)[1])
        assert raw["ref"] == compact["ref"] == entry.index["ref"] == lock.key
        assert raw["observation"] == obs
        own = set(obs["own"])
        assert own == set(raw["orders"]) == set(raw["paths"]) == set(compact["start"])
        assert all(k.startswith(lock.side + "-") for k in own)
        assert compact["orders"] == raw["orders"] == lock.receipt["answer"]
        assert compact["seen"] == {k: v["position"] for k, v in obs["contacts"].items()}
        assert compact["events"] == raw["events"]
        assert compact["score"] == raw["score"]
        assert compact.get("winner") == raw.get("winner")
        assert set(entry.index) == {"ref", "tags"}
        frame = lock.game["rounds"][lock.turn - 1]
        assert set(compact["seen"]) == set(frame["views"][lock.side]["visible"])
        for k in own:
            pos = frame["before"]["tanks"][k]["position"]
            assert compact["start"][k] == obs["own"][k]["position"] == pos
            assert entry.fact(k) == {"ref": lock.key, "unit": k, "start": pos}
        assert bool(recall.stopped(entry)) == ("stop" in entry.index["tags"])


def test_first_stop_ground_truth_from_raw_frames(corpus, question):
    games = {lock.alias: lock.game for lock in corpus[0]}
    expected = {}
    for alias in recall.GAMES:
        for frame in games[alias]["rounds"]:
            if alias == question.alias and frame["turn"] >= question.turn:
                break
            positions = {
                event["tank_id"]: frame["before"]["tanks"][event["tank_id"]]["position"]
                for event in frame["events"]
                if event["kind"] == "stop" and event["tank_id"].startswith("blue-")
            }
            if positions:
                expected[alias] = {"ref": f"{alias}.B{frame['turn']}", "units": positions}
                break
    assert [v["ref"] for v in expected.values()] == ["A1.B4", "B2.B2", "C2.B9"]
    assert recall.truth(question) == expected
    ids = [v["ref"] for v in expected.values()]
    chosen = recall.extract(question, "Indexed", {"refs": ids})
    assert chosen == [question.lookup(key).compact for key in ids]
    projection = recall.extract(question, "Adaptive", {"view": "collisions"})
    for row in projection:
        entry = question.lookup(row["ref"])
        assert entry.id.split(".")[0] in recall.GAMES
        assert row["data"]["start"] == entry.compact["start"]
        assert row["data"]["events"] == [s for s in entry.raw["events"] if " stopped " in s]
        assert row["data"]["events"]
    for value in expected.values():
        first = next(o for o in projection if o["ref"].startswith(value["ref"].split(".")[0] + "."))
        assert first["ref"] == value["ref"]
        assert recall.stopped(question.lookup(first["ref"])) == value["units"]


@pytest.mark.parametrize("ref", ["C2.B11", "C2.R9", "C1.B3", "A1.R4", "bad", "C2.B99"])
def test_hidden_current_other_side_and_other_branch_refs_denied(question, ref):
    with pytest.raises((KeyError, ValueError)):
        recall.extract(question, "Indexed", {"refs": [ref]})


def test_selector_rejects_invalid_requests(question):
    for pick in ({"refs": ["C2.B9", "C2.B9"]}, {"refs": ["C2.B1", "C2.B2", "C2.B3", "C2.B4"]}):
        with pytest.raises(ValueError):
            recall.extract(question, "Indexed", pick)
    with pytest.raises(ValueError):
        recall.extract(question, "Adaptive", {"view": "opponent_orders"})


@pytest.mark.parametrize("mode", ["Full", "Compressed"])
def test_recent_history_never_forwards_other_records(question, mode):
    for window in ledger.CFG["windows"]:
        prompt, refs = recall.direct(question, mode, window)
        assert recall.cost(prompt) + ledger.CFG["reserve"] <= window
        assert refs == [e.id for e in question.history][len(question.history) - len(refs) :]
        rows = [question.lookup(ref) for ref in refs]
        records = [e.raw if mode == "Full" else e.compact for e in rows]
        assert prompt.endswith(ledger.enc(records))


@pytest.mark.parametrize(
    ("mode", "pick"),
    [
        ("Indexed", {"refs": ["A1.B2", "A1.B3"]}),
        ("Indexed", {"refs": ["A2.B1"]}),
        ("Indexed", {"refs": ["A1.B4"], "other": "data"}),
        ("Adaptive", {"view": "collisions", "other": "data"}),
    ],
)
def test_allowlist_rejects_extra_fields_and_matches(question, mode, pick):
    with pytest.raises(ValueError):
        recall.extract(question, mode, pick)


def test_incomplete_prefix_is_not_proof(question):
    import report

    truth = recall.truth(question)
    record = dict(
        expected=truth,
        answer=truth,
        score=3,
        selection=None,
        strategy="Full",
        shown=["C2.B9", "C2.B10"],
    )
    graded = report.grade(record)
    assert graded["score"] == graded["possible"] == 0
    assert graded["facts"]["C2"]["status"] == "unsupported"
    record["answer"] = {k: None for k in truth}
    assert report.grade(record)["facts"]["C2"]["status"] == "abstained"
    record.update(answer=truth, strategy="Indexed", selection={"refs": ["C2.B9"]})
    assert report.grade(record)["score"] == 1
