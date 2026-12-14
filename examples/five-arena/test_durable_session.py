"""Recover the same turn at every durable boundary, without new captain calls."""

import json
import sqlite3
from contextlib import closing

import draft
import pytest
from session import FiveSession

from steel_onslaught.nodes.node_steel_match_ledger_effect.handlers import (
    handler_steel_match_ledger as ledger_effect,
)
from steel_onslaught.v2 import squad_rules
from steel_onslaught.v2.squad_workflow.models import identity

pytestmark = pytest.mark.integration
MATCH = "restart"


@pytest.fixture
def opening(tmp_path):
    path = tmp_path / "match.sqlite3"
    kits = {"blue": "Radar", "red": "Capacitor"}
    with closing(FiveSession.create(draft.spec(42, True), kits, path=path, match_id=MATCH)) as game:
        answers = {
            side: {tank: next(iter(menu)) for tank, menu in choices.items()}
            for side, choices in game.prepared[2].items()
        }
    return path, answers


def _submit(game, answers, side):
    return game.submit(
        side, answers[side], turn=1, command_id=f"cmd-{side}", call_id=f"call-{side}"
    )


def _rows(path):
    with closing(ledger_effect.HandlerSteelMatchLedger(path, read_only=True)) as ledger:
        return ledger.read(MATCH)


def _forbid_resolution(*args, **kwargs):
    pytest.fail("Restoring committed facts must not run the referee")


def test_restart_at_each_prefix_and_recover_the_exact_pending_work(opening, monkeypatch):
    path, answers = opening
    with closing(FiveSession.resume(MATCH, path=path)) as game:
        assert not game.locked and not game.rounds
        original = game.journal()
        blue = _submit(game, answers, "blue")
        assert game.pending_resolution is None

    with closing(FiveSession.resume(MATCH, path=path)) as game:
        assert game.locked == {"blue": answers["blue"]}
        assert _submit(game, answers, "blue") == blue

        def interrupt():
            raise RuntimeError("both committed")

        monkeypatch.setattr(game, "_resolve_pending", interrupt)
        with pytest.raises(RuntimeError, match="both committed"):
            _submit(game, answers, "red")
        start, first, second = _rows(path)
        assert [start.kind, first.kind, second.kind] == ["start", "blue", "red"]
        red = json.loads(second.payload)["receipt"]
        # Receipt order is canonical even when Blue committed first.
        parents = (red["receipt_id"], blue.receipt_id)
        work = identity("resolve", MATCH, {"turn": 1}, parents)
        assert game.pending_resolution == work
        assert game.journal() == original

    with monkeypatch.context() as replay:
        replay.setattr(squad_rules, "resolve_round", _forbid_resolution)
        with closing(FiveSession.resume(MATCH, path=path, recover=False)) as game:
            assert game.pending_resolution == work
            assert game.locked == answers and not game.rounds
            assert game.journal() == original
            with pytest.raises(ValueError, match="Read-only"):
                _submit(game, answers, "red")
        assert _rows(path) == (start, first, second)

    with closing(FiveSession.resume(MATCH, path=path)) as game:
        assert not game.locked and game.pending_resolution is None
        assert len(game.rounds) == 1
        assert game.rounds[0]["calls"] == {"blue": "call-blue", "red": "call-red"}
        assert _submit(game, answers, "red").model_dump(mode="json") == red
        assert _submit(game, answers, "blue") == blue
        game.verify()
        completed = game.journal()
    *prefix, outcome = _rows(path)
    assert prefix == [start, first, second]
    assert (outcome.kind, outcome.command_id) == ("outcome", work)
    committed = json.loads(outcome.payload)
    assert committed["parents"] == list(parents)
    units = committed["units"]
    assert len(units) == 10
    assert committed["result"]["caused_by"] == [fact["event_id"] for fact in units]
    assert json.loads(completed)["records"] == [*units, committed["result"]]

    monkeypatch.setattr(squad_rules, "resolve_round", _forbid_resolution)
    with closing(FiveSession.resume(MATCH, path=path, recover=False)) as game:
        assert game.journal() == completed and len(game.rounds) == 1


def test_lost_receipt_after_outcome_commit_never_repeats_the_turn(opening, monkeypatch):
    path, answers = opening

    def interrupt(*args):
        raise RuntimeError("lost acknowledgement")

    with closing(FiveSession.resume(MATCH, path=path)) as game:
        _submit(game, answers, "red")
        monkeypatch.setattr(game, "_publish", interrupt)
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            _submit(game, answers, "blue")
        assert game.rounds == [] and not json.loads(game.journal())["records"]
        saved = _rows(path)
        assert saved[-1].kind == "outcome"

    monkeypatch.setattr(squad_rules, "resolve_round", _forbid_resolution)
    with closing(FiveSession.resume(MATCH, path=path)) as game:
        assert game.state.number == 2 and len(game.rounds) == 1
        receipt = _submit(game, answers, "blue")
        assert receipt.model_dump(mode="json") == json.loads(saved[2].payload)["receipt"]
        with pytest.raises(ValueError, match="Conflicting"):
            game.submit("blue", answers["blue"], turn=1, command_id="cmd-blue", call_id="other")
        assert game.pending_resolution is None
        assert _rows(path) == saved


def test_storage_failure_keeps_both_locks_and_no_candidate_facts(opening):
    path, answers = opening
    with (
        closing(FiveSession.resume(MATCH, path=path)) as game,
        closing(sqlite3.connect(path, isolation_level=None)) as db,
    ):
        original = game.journal()
        db.execute(
            """CREATE TRIGGER fail_outcome AFTER INSERT ON steel_match_ledger
               WHEN NEW.kind = 'outcome' BEGIN SELECT RAISE(FAIL, 'write failed'); END"""
        )
        with pytest.raises(sqlite3.IntegrityError, match="write failed"):
            game.play(answers)
        assert [r.kind for r in _rows(path)] == ["start", "red", "blue"]
        assert game.locked == answers and game.journal() == original
        assert not game.rounds and game.state.number == 1
        work = game.pending_resolution
        db.execute("DROP TRIGGER fail_outcome")
        state, frame = game.play(answers)
        assert state.number == 2 and frame["turn"] == 1
        assert _rows(path)[-1].command_id == work


def test_bad_last_order_cannot_lock_a_partial_team_or_replace_a_prior_lock(opening):
    path, answers = opening
    invalid = answers | {"blue": answers["blue"] | {"blue-5": "Outside menu"}}
    with closing(FiveSession.resume(MATCH, path=path)) as game:
        with pytest.raises(ValueError, match="outside menu"):
            game.play(invalid)
        assert not game.locked and len(_rows(path)) == 1
        _submit(game, answers, "red")
        before = _rows(path)
        with pytest.raises(ValueError, match="outside menu"):
            _submit(game, invalid, "blue")
        assert game.locked == {"red": answers["red"]}
        assert _rows(path) == before and game.command_id(1, "blue") is None
        _submit(game, answers, "blue")
        assert len(game.rounds) == 1


def test_read_only_resume_never_creates_a_missing_match_file(tmp_path):
    path = tmp_path / "missing.sqlite3"
    with pytest.raises(ValueError, match="existing"):
        FiveSession.resume(MATCH, path=path, recover=False)
    assert not path.exists()
