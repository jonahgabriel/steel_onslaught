"""The battery runner REFUSES arms whose resolved pilot kind is human.

`so play`'s interactive pilot must never enter a battery: a battery is a
headless, resumable, pre-registered experiment, and a human seat would block
the tick loop on stdin and turn recorded cells into human-variance. The guard
is mechanical (battery/runner.py ``_refuse_human_pilot``) and fires at
prepare time — before ANY cell runs or registers progress — on both seat
resolution paths (loadout-resolved spec and overlay-composed spec).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from steel_onslaught.battery.runner import run_battery_pass
from steel_onslaught.ledger.sqlite_ledger import SQLiteLedger
from tests.battery.conftest import PASSIVE_A, PASSIVE_B, make_experiment

_LOADOUTS_DIR = Path("contracts_data/loadouts")


def _human_loadout(tmp_path: Path) -> Path:
    """A budget-valid loadout whose pilot resolves to the human terminal spec."""
    data = yaml.safe_load(
        (_LOADOUTS_DIR / "proof_red_defensive_passive.yaml").read_text(encoding="utf-8")
    )
    data["pilot_id"] = "pilot.template.human"
    path = tmp_path / "human_seat.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


@pytest.mark.unit
def test_battery_refuses_human_piloted_arm(tmp_path: Path, ledger_path: Path) -> None:
    experiment = make_experiment(
        arms=[
            {
                "arm_id": "human_seat",
                "loadout_a_ref": str(_human_loadout(tmp_path)),
                "loadout_b_ref": PASSIVE_B,
            }
        ]
    )
    with pytest.raises(ValueError, match="human_pilot_in_battery"):
        run_battery_pass(experiment, ledger_path=ledger_path)
    # Refusal fires at prepare time — after contract registration, before any
    # cell runs: the ledger holds ZERO match events.
    assert SQLiteLedger(ledger_path).read_match_ids() == []


@pytest.mark.unit
def test_stock_battery_refuses_exemplar_declaring_experiment(ledger_path: Path) -> None:
    """A v2 experiment whose arms declare exemplar_refs must NOT run through the
    stock (non-injecting) battery path — that would run the fed arms CLEAN and
    silently void the pre-registered binding. Refuse loudly, before any cell,
    and point at the registered exemplar driver."""
    experiment = make_experiment(
        schema_version=2,
        arms=[
            {
                "arm_id": "fed",
                "loadout_a_ref": PASSIVE_A,
                "loadout_b_ref": PASSIVE_B,
                "exemplar_refs": ["pack.glm.berserker_v1"],
            }
        ],
    )
    with pytest.raises(ValueError, match="exemplar_arms_require_driver"):
        run_battery_pass(experiment, ledger_path=ledger_path)
    assert SQLiteLedger(ledger_path).read_match_ids() == []


@pytest.mark.unit
def test_battery_refuses_human_overlay_composed_arm(tmp_path: Path, ledger_path: Path) -> None:
    overlay = tmp_path / "human_overlay.yaml"
    overlay.write_text(
        yaml.safe_dump(
            {"target": "pilot.template.human", "parameters": {"input_surface": "terminal"}}
        ),
        encoding="utf-8",
    )
    experiment = make_experiment(
        arms=[
            {
                "arm_id": "human_overlay",
                "loadout_a_ref": "proof_red_defensive_passive",
                "loadout_b_ref": PASSIVE_B,
                "overlay_refs": [str(overlay)],
            }
        ]
    )
    with pytest.raises(ValueError, match="human_pilot_in_battery"):
        run_battery_pass(experiment, ledger_path=ledger_path)
