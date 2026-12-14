import sys
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

base = sys.argv[1]
errors = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for width, height in [(1280, 880), (390, 844), (355, 780)]:
        page = b.new_page(viewport={"width": width, "height": height})
        page.on("pageerror", lambda e: errors.append(str(e)))
        response = page.goto(base)
        assert response.ok, response.status
        assert page.locator("#test button").count() == 12, errors
        assert page.locator("#matrix button").count() == 28
        assert page.locator("#records .live-row").count() == 9
        assert page.locator("#findings .pass").count() == 3
        assert "694 + 866" in page.locator("#steps").inner_text()
        assert page.locator("#difference").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        cost = page.get_by_text("Did retrieval reduce total input?")
        cost.click()
        assert "61,413" in page.locator("#measured").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        cost.click()
        page.evaluate("window.scrollTo(0,0)")
        page.locator('#caps [data-cap="131072"]').click()
        page.get_by_role("button", name="Luna Full 2 of 3").click()
        assert page.locator("#findings .miss").count() == 1
        page.locator('#caps [data-cap="4096"]').click()
        assert page.locator("#test button").count() == 4
        page.locator('#matrix [data-window="2048"][data-mode="Full"]').click()
        assert page.locator("#rate").inner_text() == "0.6%"
        page.locator("#case").select_option("C2.B11")
        page.locator("#window").select_option("4096")
        page.locator('#modes [data-mode="Indexed"]').click()
        assert page.locator("#rate").inner_text() == "100.0%"
        assert "C2.B9" in page.locator("#excerpt").inner_text()
        page.reload()
        assert "C2.B9" in page.locator("#excerpt").inner_text()
        page.locator("#pilot").select_option("A1.B8")
        assert "All briefings" in page.locator("#difference").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if width == 1280:
            urls = page.evaluate(
                "[...Object.values(D.replays),...D.samples.map(r=>r.link),...D.live.map(r=>r.link)]"
            )
            replay = b.new_page()
            replay.set_default_timeout(5000)
            replay.on("pageerror", lambda e: errors.append(str(e)))
            for path in sorted(set(urls)):
                url = urljoin(base, path)
                replay.goto("about:blank")
                assert replay.goto(url).ok
                replay.wait_for_function('document.querySelector("svg#board")?.childElementCount>1')
                replay.wait_for_timeout(180)
                assert replay.url == url, (url, replay.url)
            assert page.request.get(urljoin(base, "results.json")).json()["usage"]["count"] == 65
            print(len(set(urls)), "replay URLs checked")
        print("passed", width)
        page.close()
    b.close()
assert not errors, errors
