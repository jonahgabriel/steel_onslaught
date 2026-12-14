"""The operator can publish a completed comparison without publishing the draw key."""

import json

import draft
import experiment
import pytest

pytestmark = pytest.mark.integration


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["captains", "pilots"])
def test_separate_resolution_and_playback(tmp_path, mode, monkeypatch):
    ruleset = experiment.Experiment.model_validate_json((draft.ROOT / "movement.json").read_bytes())
    key = 2**249 + 17
    draw = draft.spec(283463311, True)
    experiment.simulate(tmp_path, ruleset, draw, draft.CFG, seed=key, mode=mode, policy="mobile")
    first = experiment.report(tmp_path, verify=True)
    assert str(key) not in json.dumps(first)
    classic, movement = first["games"]
    assert classic["kits"] == movement["kits"]
    assert classic["behavior"] != movement["behavior"]
    assert classic["rounds"][0]["orders"] == movement["rounds"][0]["orders"]
    assert not experiment.summary(classic)["rolls"] and experiment.summary(movement)["rolls"]
    assert all(g["rounds"][-1]["after"]["winner"] for g in first["games"])

    def forbidden(*args, **kwargs):
        pytest.fail("Replay must not ask for choices or compute outcomes")

    from steel_onslaught.v2 import squad_rules

    monkeypatch.setattr(squad_rules, "resolve_round", forbidden)
    monkeypatch.setattr(experiment.controllers, "scripted_orders", forbidden)
    monkeypatch.setitem(draft.CFG, "sight", 0)
    assert experiment.report(tmp_path) == first


@pytest.mark.parametrize(
    "bad", [{"seed": 5}, {"version": "unknown"}, {"brawler": {"ranged_skill": 101}}]
)
def test_invalid_second_profile_cannot_start_the_first(tmp_path, bad):
    doc = json.loads((draft.ROOT / "movement.json").read_bytes())
    doc["arms"][1]["combat"].update(bad)
    with pytest.raises(ValueError):
        experiment.simulate(
            tmp_path,
            experiment.Experiment.model_validate(doc),
            draft.spec(4, True),
            draft.CFG,
            seed=9,
            policy="mobile",
            mode="captains",
        )
    assert not (tmp_path / "private").exists()


def test_wide_terrain_error_before_creating_a_journal(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.argv", ["experiment.py", str(tmp_path), "--wide", "--terrain", "screens"]
    )
    with pytest.raises(SystemExit) as err:
        experiment.main()
    assert err.value.code == 2
    assert "Omit --wide" in capsys.readouterr().err
    assert not (tmp_path / "private").exists()
