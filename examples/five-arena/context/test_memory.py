"""Memory contracts on synthetic turns, without archives, tokenizer or model calls."""

import json
from dataclasses import replace

import ledger
import matrix
import pytest
import recall
import report
import run_choice

pytestmark = pytest.mark.unit


@pytest.fixture
def lock(monkeypatch):
    # Charge one unit per character so exact window boundaries are reproducible.
    for module in (matrix, recall, run_choice):
        monkeypatch.setattr(module, "cost", len)
    body = {"own": {"blue-1": {"position": [2, 3]}}, "contacts": {}}
    state = {"tanks": {"blue-1": {"hull": 5}}, "scores": {"blue": 0, "red": 0}, "winner": None}
    orders = {"blue-1": "Press 4,3", "red-1": "hidden"}
    history = []
    for batch, alias in enumerate(recall.GAMES):
        game = {"draw": {"id": alias}}
        parent = ledger.digest([alias, "blue"])
        for turn in (1, 2):
            stops = ["red-1"] if turn == 1 else ["blue-1"]
            row = dict(
                turn=turn,
                orders=orders,
                choices=orders,
                before=state,
                after=state,
                paths={"blue-1": [[3, 3]], "red-1": [[7, 8]]},
                events=[dict(kind="stop", tank_id=k, reason="occupied") for k in stops],
            )
            entry = ledger.project(game, row, "blue", body, batch, alias, parent)
            history.append(entry)
            parent = entry.sha
    return ledger.Lock(
        "test",
        "C2",
        {"draw": {"id": "C2"}},
        "blue",
        3,
        "orders",
        {},
        {"tokens": {"input": 10}},
        tuple(history),
    )


def test_projection_and_visibility(lock):
    first, stopped = lock.history[:2]
    assert first.index == {"ref": "A1.B1", "tags": ["quiet"]}
    assert stopped.parent == first.sha
    assert "red-1" not in ledger.enc([first.raw, first.compact, first.index])
    assert first.raw["paths"] == {"blue-1": [[3, 3]]}
    assert "paths" not in first.compact
    assert first.compact["start"] == {"blue-1": [2, 3]}
    assert recall.extract(lock, "Indexed", {"refs": ["A1.B1"]}) == [first.compact]
    rows = recall.extract(lock, "Adaptive", {"view": "collisions"})
    assert [r["ref"] for r in rows] == ["A1.B2", "B2.B2", "C2.B2"]
    assert set(rows[0]["data"]) == {"start", "events"}
    assert recall.truth(lock)["C2"] == {"ref": "C2.B2", "units": {"blue-1": [2, 3]}}


def test_outside_scope(lock):
    for ref in (lock.key, "C2.B4", "C2.R1"):
        with pytest.raises(KeyError):
            recall.extract(lock, "Indexed", {"refs": [ref]})
    other = replace(lock, side="red")
    assert lock.scope() != other.scope()
    with pytest.raises(KeyError):
        other.lookup("C2.B1")


def test_bad_selectors(lock):
    for refs in (["Z8.B1"], ["A1.B1", "A1.B1"], ["A1.B1", "A1.B2"]):
        with pytest.raises(ValueError):
            recall.extract(lock, "Indexed", {"refs": refs})
    with pytest.raises(ValueError):
        recall.extract(lock, "Adaptive", {"view": "scores", "extra": True})
    with pytest.raises(ValueError):
        recall.extract(lock, "Adaptive", {"view": "raw"})
    with pytest.raises(ValueError):
        json.loads('{"refs":[],"refs":[]}', object_pairs_hook=ledger.pilot.unique_fields)


@pytest.mark.parametrize("mode", ["Full", "Compressed", "Indexed", "Adaptive"])
def test_known_address_charges_fetch_and_output(lock, mode):
    texts = matrix.project_views([lock])
    newest = lock.history[-1]
    room = 10000
    pack = matrix.populate(lock, texts, room, mode)
    extra = 0
    for entry in lock.history:
        found, used, pull, field = matrix.query(lock, texts, pack, entry, mode, room)
        assert found and used + ledger.CFG["reserve"] <= room
        assert pull == (mode in {"Indexed", "Adaptive"})
        charge = texts[entry.sha]["cost"][field] if pull else 0
        assert used == pack["used"] + charge
        extra = max(extra, charge)
    # The tightest window for the entire pack includes the largest possible fetch.
    exact = pack["used"] + extra + ledger.CFG["reserve"]
    assert matrix.populate(lock, texts, exact, mode)["refs"] == pack["refs"]
    assert lock.history[0].id not in matrix.populate(lock, texts, exact - 1, mode)["refs"]
    tiny = matrix.populate(lock, texts, ledger.CFG["reserve"], mode)
    assert not tiny["eligible"] and not tiny["refs"]
    assert not matrix.query(lock, texts, tiny, newest, mode, ledger.CFG["reserve"])[0]


@pytest.mark.parametrize("mode", ["Full", "Compressed"])
def test_recent_suffix_exact_fit(lock, mode):
    recent = replace(lock, history=lock.history[-2:])
    prompt, refs = recall.direct(recent, mode, 10000)
    limit = len(prompt) + ledger.CFG["reserve"]
    assert refs == ["C2.B1", "C2.B2"]
    assert recall.direct(lock, mode, limit) == (prompt, refs)
    assert recall.direct(lock, mode, limit - 1)[1] == ["C2.B2"]


def test_incomplete_history_requires_abstention(lock):
    truth = recall.truth(lock)
    record = dict(
        strategy="Full",
        selection=None,
        expected=truth,
        score=2,
        shown=["B2.B2", "C2.B1", "C2.B2"],
        answer={**truth, "A1": None},
    )
    grade = report.grade(record)
    assert grade["possible"] == grade["score"] == 1
    assert {k: v["status"] for k, v in grade["facts"].items()} == {
        "A1": "abstained",
        "B2": "unsupported",
        "C2": "exact",
    }
    record.update(strategy="Indexed", selection={"refs": ["B2.B2", "C2.B2"]})
    assert report.grade(record)["score"] == 2
    record.update(strategy="Adaptive", selection={"view": "scores"})
    assert report.grade(record)["possible"] == 0


@pytest.mark.parametrize(
    "entry",
    [
        "unknown",
        {"ref": "A1.B4", "units": []},
        {"ref": "A1.B4", "units": {"blue-1": [True, 4]}},
        {"ref": "A1.B4", "units": {"blue-1": [5, 4]}, "extra": "untrusted"},
        {"ref": "A1.B4", "units": {"red-3": [5, 4]}},
    ],
)
def test_reject_malformed_recall(entry):
    with pytest.raises(ValueError):
        recall.validate_answers({"A1": entry, "B2": None, "C2": None})


def test_valid_shapes_can_be_graded_even_if_the_fact_is_wrong():
    answer = {"ref": "A1.B8", "units": {"blue-1": [5, 4]}}
    recall.validate_answers({"A1": answer, "B2": None, "C2": None})
