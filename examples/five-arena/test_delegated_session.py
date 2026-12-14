"""Exercise the delegated front door against synthetic native ONEX receipts."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import draft
import matches
import pilot
import pytest
import trial
from session import FiveSession
from test_trial import make_delegate

from steel_onslaught.nodes.node_steel_match_ledger_effect.handlers import (
    handler_steel_match_ledger as ledger,
)
from steel_onslaught.v2.squad_workflow.durable import MissingMatchError

pytestmark = pytest.mark.integration


def test_resume_protects_one_captain_and_rebuilds_the_finished_replay(tmp_path, monkeypatch):
    delegate = make_delegate(tmp_path, monkeypatch)
    draw = draft.spec(42, True)
    name = draw["id"]
    root = tmp_path / name
    db = root / "match.sqlite3"
    calls = Counter()

    def dispatch(args, **kwargs):
        stage = Path(args[args.index("--state-root") + 1]).parent.name
        calls[stage] += 1
        if stage == "round-02-red" and calls[stage] == 1:
            raise RuntimeError("red unavailable")
        return delegate(args, **kwargs)

    monkeypatch.setattr(pilot.subprocess, "run", dispatch)
    for side in draft.SIDES:
        draft.buy(draw, side, True)
    # Simulate interruption after database creation but before the opening.
    db.touch(mode=0o600)
    with ThreadPoolExecutor(max_workers=2) as pool:
        with pytest.raises(RuntimeError, match="red unavailable"):
            matches.play(draw, True, pool)
        with closing(FiveSession.resume(name, path=db, recover=False)) as match:
            assert set(match.locked) == {"blue"}
            assert len(match.rounds) == 1
            accepted = pilot.read(root / "round-02-blue" / "accepted.json")
            assert match.calls == {"blue": accepted["receipt"]["runId"]}
        before_replay = db.stat().st_mtime_ns, db.read_bytes()
        snapshot, records = matches.play(draw, False, pool, snapshot=True)
        assert len(snapshot["rounds"]) == 1 and len(records) == 2
        assert accepted["receipt"]["runId"] not in str(snapshot)
        with pytest.raises(ValueError, match="No committed outcome"):
            matches.play(draw, False, pool)

        # A longer projection cannot supply an outcome missing from the ledger.
        path = root / "progress.json"
        published = pilot.read(path)
        pilot.write(path, dict(published, rounds=published["rounds"] * 2))
        with pytest.raises(ValueError, match="No committed outcome"):
            matches.play(draw, False, pool, snapshot=True)
        pilot.write(path, published)
        assert (db.stat().st_mtime_ns, db.read_bytes()) == before_replay

        # A missing proof cannot be replaced with another call or a new lock.
        proof = root / "round-02-blue" / "accepted.json"
        proof.rename(proof.with_suffix(".withheld"))
        before = calls.copy()
        with pytest.raises(FileNotFoundError):
            matches.play(draw, True, pool)
        assert calls == before
        proof.with_suffix(".withheld").rename(proof)

        finished = matches.play(draw, True, pool)
        assert finished[0]["rounds"][-1]["after"]["winner"]
        assert calls["round-02-red"] == 2
        assert calls["round-02-blue"] == 1
        assert calls["round-01-red"] == calls["round-01-blue"] == 1

        def reject(*args, **kwargs):
            pytest.fail("A stored order should never repeat inference")

        monkeypatch.setattr(pilot.subprocess, "run", reject)

        # Simulate loss of the acknowledgement and derived files after the final commit.
        (root / "terminal.json").rename(root / "old-terminal.json")
        (root / "progress.json").rename(root / "old-progress.json")
        with monkeypatch.context() as checks:

            def forbid_compute(*args, **kwargs):
                pytest.fail("Replaying a committed outcome must not call the referee")

            checks.setattr(matches.arena.rules, "resolve_round", forbid_compute)
            assert matches.play(draw, True, pool) == finished
            assert matches.play(draw, False, pool) == finished
        for filename in ("terminal.json", "progress.json"):
            assert pilot.read(root / filename) == pilot.read(root / f"old-{filename}")

        # Legacy receipt archives can be reconstructed without creating a database.
        db.rename(root / "saved.sqlite3")
        assert matches.play(draw, False, pool) == finished
        assert not db.exists()


def test_altered_draw_stops_before_shop_lookup():
    draw = draft.spec(42, True)
    draw["id"] = "elsewhere"

    def reject(*args, **kwargs):
        pytest.fail("Invalid input reached a captain")

    with ThreadPoolExecutor(max_workers=1) as pool, pytest.raises(ValueError):
        matches.play(draw, True, pool, request=reject)


def test_controller_cannot_replace_an_accepted_choice(tmp_path, monkeypatch):
    delegate = make_delegate(tmp_path, monkeypatch)
    monkeypatch.setattr(pilot.subprocess, "run", delegate)
    draw = draft.spec(42, True)
    record = draft.buy(draw, "red", True)
    other = next(k for k in draft.CFG["kits"] if k != record["answer"]["kit"])
    with pytest.raises(ValueError, match="validated ONEX receipt"):
        matches.log(dict(record, answer={"kit": other}), draw["id"], "shop-red")


@pytest.mark.parametrize("filename", ["terminal.json", "progress.json"])
def test_no_live_start_or_shop_calls_when_a_published_game_lost_its_ledger(
    tmp_path, monkeypatch, filename
):
    def reject(*args, **kwargs):
        pytest.fail("Missing ledger reached a shop or inference call")

    monkeypatch.setattr(pilot, "request", reject)
    monkeypatch.setattr(pilot, "ROOT", tmp_path / "private")
    original = draft.CFG.copy()
    try:
        trial.prepare(tmp_path, [42], True)
        draw = draft.spec(42, False)
        case = pilot.ROOT / draw["id"]
        case.mkdir(parents=True)
        pilot.write(case / filename, {"rounds": []})
        with ThreadPoolExecutor(max_workers=2) as pool, pytest.raises(MissingMatchError):
            matches.play(draw, True, pool)
        with pytest.raises(MissingMatchError):
            trial.run(tmp_path, [42], live=True)
        assert not (case / "match.sqlite3").exists()
    finally:
        draft.CFG.clear()
        draft.CFG.update(original)


def test_recovery_validates_both_provider_receipts_before_joining(tmp_path, monkeypatch):
    delegate = make_delegate(tmp_path, monkeypatch)
    monkeypatch.setattr(pilot.subprocess, "run", delegate)
    draw = draft.spec(42, True)
    name = draw["id"]
    root = tmp_path / name
    path = root / "match.sqlite3"
    for side in draft.SIDES:
        draft.buy(draw, side, True)

    append = ledger.HandlerSteelMatchLedger.handle

    def interrupt(self, entry):
        if entry.kind == "outcome":
            raise OSError("lost power")
        return append(self, entry)

    def resume_request(case, stage, text, schema, live=False):
        if stage.startswith("round-02-"):
            raise RuntimeError("stop after recovered turn")
        assert not live, "A committed lock must not be reissued"
        return pilot.request(case, stage, text, schema, live=False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        with monkeypatch.context() as crash:
            crash.setattr(ledger.HandlerSteelMatchLedger, "handle", interrupt)
            with pytest.raises(OSError, match="lost power"):
                matches.play(draw, True, pool)
        with closing(FiveSession.resume(name, path=path, recover=False)) as match:
            assert match.pending_resolution and not match.rounds
            sealed = match.calls
        assert set(sealed) == set(draft.SIDES)

        for side in draft.SIDES:
            proof = root / f"round-01-{side}" / "accepted.json"
            proof.rename(proof.with_suffix(".withheld"))
            before = path.read_bytes()
            with pytest.raises(FileNotFoundError):
                matches.play(draw, True, pool, request=resume_request)
            assert path.read_bytes() == before
            assert not (root / "progress.json").exists()
            proof.with_suffix(".withheld").rename(proof)

        with pytest.raises(RuntimeError, match="stop after recovered turn"):
            matches.play(draw, True, pool, request=resume_request)
        with closing(FiveSession.resume(name, path=path, recover=False)) as match:
            assert match.pending_resolution is None
            assert len(match.rounds) == 1
            assert match.rounds[0]["calls"] == sealed


def test_bad_controller_proof_does_not_discard_the_other_captain(tmp_path, monkeypatch):
    delegate = make_delegate(tmp_path, monkeypatch)
    monkeypatch.setattr(pilot.subprocess, "run", delegate)
    draw = draft.spec(42, True)
    name = draw["id"]
    for side in draft.SIDES:
        draft.buy(draw, side, True)

    def tamper(case, stage, text, schema, live=False):
        record = pilot.request(case, stage, text, schema, live=live)
        if stage == "round-01-red":
            record["answer"] = {}
        return record

    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        pytest.raises(ValueError, match="validated ONEX receipt"),
    ):
        matches.play(draw, True, pool, request=tamper)
    root = tmp_path / name
    with closing(FiveSession.resume(name, path=root / "match.sqlite3", recover=False)) as match:
        assert set(match.locked) == {"blue"}
        assert not match.rounds
    assert not (root / "progress.json").exists()
