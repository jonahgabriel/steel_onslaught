"""Exercise the self-contained experiment replay with two real, opposite rolls."""

import os

import draft
import opening
import pytest
import shadow
import trial
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.integration


def arm(title, chance):
    draw = draft.spec(283463311, True)
    kits = {"red": "Plating", "blue": "Capacitor"}
    skill = dict(critical_chance=100, critical_bonus=2, variance=1, accuracy_per_step=-3)
    combat = dict(
        version="squad-combat.v1",
        seed=5101,
        brawler=skill,
        sniper=skill,
        min_chance=chance,
        max_chance=chance,
    )
    board, request = opening.resolve_opening(draw, kits, combat=combat)
    first = next(shadow.scripted_frames(draw, kits, request.initial, "mobile"))
    return dict(
        title=title,
        draw=dict(draw, id=title),
        kits=kits,
        board=board,
        initial=first["before"],
        rounds=[first],
        behavior="a" * 64,
        source="b" * 64,
        rules=f"Hit chance fixed at {chance}%.",
    )


def test_switch_preserves_phase_and_team_view_hides_referee_details(tmp_path):
    report = dict(
        experiment=dict(version="five-experiment.v1", policy="mobile", mode="captains"),
        protocol=draft.CFG,
        analysis=dict(contacts=[]),
        games=[arm("Critical", 100), arm("Miss", 0)],
    )
    path = tmp_path / "replay.html"
    path.write_text(trial.render(report))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        page = browser.new_page(viewport=dict(width=375, height=780))
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.goto(path.as_uri())
        assert not errors
        assert page.locator("#shop").is_hidden() and page.locator("#download").is_hidden()
        page.locator("#diverge").click()
        assert page.locator("#seek").input_value() == "2"
        assert "critical hit" in page.locator("#contrast").inner_text()
        roll = page.locator("#facts .roll").first
        roll.locator("summary").click()
        for text in ["accuracy", "evasion", "Critical roll", "variation"]:
            assert text in roll.inner_text()
        page.locator("#pair").click()
        assert page.locator("#seek").input_value() == "2"
        assert "missed the hit roll" in page.locator("#facts").inner_text()
        assert "needed 0 or less" in page.locator("#facts .roll").first.inner_text()
        page.locator("#game").select_option("Critical")
        assert page.locator("#seek").input_value() == "2"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        for side in draft.SIDES:
            page.locator(f"[data-view={side}]").click()
            assert page.locator("#difference").is_hidden()
            assert page.locator("#record").is_hidden()
            assert not page.locator(".roll").count()
            for key in ("receipts", "contrast", "profile"):
                assert not page.locator("#" + key).text_content()
        assert not errors
        browser.close()
