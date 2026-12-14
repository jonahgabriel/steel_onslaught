"""Frame-level parity checks with scripted captains, no live model calls."""

import json
from copy import deepcopy

import arena
import draft
import pytest
from shadow import RoundShadow, main, scripted_frames

pytestmark = pytest.mark.unit


def scenario():
    draw = draft.spec(283463311, True)
    kits = {"red": "Plating", "blue": "Capacitor"}
    _, state = arena.opening(draw, kits)
    return RoundShadow(draw, kits, state), scripted_frames(draw, kits, state, "mobile")


@pytest.mark.slow
def test_rebuilds_captain_views_before_accepting_orders():
    shadow, frames = scenario()
    first = next(frames)
    forged = deepcopy(first)
    forged["views"]["blue"]["visible"].append("red-1")
    with pytest.raises(ValueError, match="turn 1 in views"):
        shadow.compare(forged)
    forged = deepcopy(first)
    forged["choices"]["red-1"] = "Not in menu"
    with pytest.raises(ValueError, match="Unknown shadow choice"):
        shadow.compare(forged)
    assert not any(shadow.workflow.view()["ready"].values())
    shadow.compare(first)
    for frame in frames:
        shadow.compare(frame)
    assert shadow.workflow.view()["status"] == "finished"
    shadow.verify()


@pytest.mark.slow
def test_credit_drift_is_detected_even_when_state_is_unchanged(monkeypatch):
    for key, value in json.loads((draft.ROOT / "wide.json").read_bytes()).items():
        monkeypatch.setitem(draft.CFG, key, value)
    shadow, frames = scenario()
    for _ in range(6):
        shadow.compare(next(frames))
    seventh = next(frames)
    (award,) = (
        e for e in seventh["events"] if e["kind"] == "capacitor" and e["target"] == "blue-3"
    )
    assert award["amount"] == 1
    assert seventh["after"]["tanks"]["blue-3"]["pressure"] == 6
    # The nearby Support could have supplied the last point instead.
    award.update(kind="support", tank_id="blue-5")
    with pytest.raises(ValueError, match="turn 7 in events"):
        shadow.compare(seventh)
    assert shadow.workflow.view()["current"] == seventh["after"]


def test_incomplete_or_incorrectly_typed_frames_do_not_verify():
    shadow, frames = scenario()
    first = next(frames)
    with pytest.raises(ValueError, match="incomplete"):
        shadow.verify()
    with pytest.raises(ValueError, match="in turn"):
        shadow.compare(dict(first, turn=True))
    assert not any(shadow.workflow.view()["ready"].values())
    shadow.compare(first)
    with pytest.raises(ValueError, match="incomplete"):
        shadow.verify()
    shadow.verify(require_finished=False)


def test_rebuild_uses_frozen_cloak_and_sight(monkeypatch):
    draw = draft.spec(283463311, True)
    kits = {"red": "Plating", "blue": "Capacitor"}
    _, state = arena.opening(draw, kits)
    shadow = RoundShadow(draw, kits, state)
    first = next(scripted_frames(draw, kits, state, "mobile"))
    assert first["cloaked"]
    unit = arena.unit(draw, first["cloaked"][0])
    unit["cloak"] = False
    monkeypatch.setitem(draft.CFG, "sight", 128)
    shadow.compare(first)
    shadow.verify(require_finished=False)


@pytest.mark.slow
def test_cli_reports_the_complete_match_without_private_orders(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["shadow.py", "--seed", "283463311"])
    main()
    summary = json.loads(capsys.readouterr().out)
    assert summary["verified"] and summary["turns"] > 0
    assert set(summary) == {
        "match",
        "size",
        "policy",
        "kits",
        "turns",
        "score",
        "winner",
        "verified",
    }
