"""Exercise a generated replay at a URL, compare each view with its recorded events."""

import argparse
import base64
import json
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.request import url2pathname

from playwright.sync_api import Page, sync_playwright

VIEWS = ("referee", "red", "blue")
SIZES = ((1376, 880), (390, 844), (320, 700))


def load(page: Page, url: str) -> dict[str, Any]:
    page.goto(url, wait_until="domcontentloaded")
    source = urljoin(page.url, "results.json")
    parsed = urlparse(source)
    if parsed.scheme == "file":
        return json.loads(Path(url2pathname(parsed.path)).read_text())
    response = page.request.get(source)
    assert response.ok, f"results.json returned {response.status}"
    return response.json()


# Check each rendered phase against the independent results file. Do not assume
# a winner, surviving units, a radar purchase, or any particular number of turns.
FRAMES = """
({rounds, perspective})=>{
 const input=document.getElementById('seek'), board=document.getElementById('board');
 const ref=perspective==='referee';
 const actual=new Set(),hidden=new Set();
 let turns=0;
 function same(a,b,tag){
   if(JSON.stringify(a)!==JSON.stringify(b)) throw Error(tag+' '+perspective+
   ' phase '+input.value+' got '+JSON.stringify(a)+' expected '+JSON.stringify(b));
 }
 same(Number(input.max),rounds.length*3-1,'last phase');
 for(const [ri,r] of rounds.entries()){
  for(let p=0;p<3;p++){
   input.value=ri*3+p;
   input.dispatchEvent(new Event('input',{bubbles:true}));
   turns++;
   const s=p===2?r.after:r.before;
   const live=Object.entries(s.tanks).filter(([id,t])=>t.hull>0).map(([id])=>id);
   const visible=ref?[]:r.views[perspective].visible;
   const own=id=>ref||id.startsWith(perspective+'-');
   const shown=live.filter(id=>own(id)||(p===0&&visible.includes(id)));
   const dom=[...board.querySelectorAll('[data-unit]')].map(el=>el.dataset.unit);
   same(dom.sort(),shown.sort(),'map visibility');
   for(const el of board.querySelectorAll('[data-unit]')){
    const id=el.dataset.unit;
    const pos=own(id)?(p===1?r.paths[id]?.at(-1):null)||s.tanks[id].position:
      r.views[perspective].contacts[id].position;
    same(el.getAttribute('aria-label').includes('('+pos.join(', ')+')'),true,'position '+id);
   }
   const expectedShots=p===2&&ref?r.events.filter(e=>e.kind==='shot').length:0;
   same(board.querySelectorAll('[data-shot]').length,expectedShots,'shot count');
   same(board.innerHTML.match(/NaN|undefined/g),null,'invalid map');
   same(document.getElementById('timeline').querySelector('[aria-current=true]').dataset.turn,String(r.turn),'turn');
   for(const t of ['red','blue']){
    const label=document.querySelector('#score .'+t+' strong').textContent;
    same(Number(label.split(' ').at(-1)),s.scores[t],'score '+t);
   }
   if(!ref){
    for(const id of live.filter(k=>!own(k))){
     if(shown.includes(id))actual.add(id);
     else hidden.add(id);
    }
    same(board.querySelectorAll('[data-shot]').length,0,'shot exposure');
    for(const el of board.querySelectorAll('[data-route]'))
      same(own(el.dataset.route),true,'enemy route');
    for(const el of document.querySelectorAll('[data-focus]'))
      same(own(el.dataset.focus),true,'enemy order');
    for(const name of ['compare','receipts'])
      same(document.getElementById(name).textContent,'','private data');
    for(const name of ['shop','record','download'])
      same(document.getElementById(name).hidden,true,'private panel');
   }
   if(document.documentElement.scrollWidth>innerWidth+1)throw Error('page overflow at '+innerWidth);
   if(board.clientWidth<240||board.clientHeight<240)
      throw Error('small board '+board.clientWidth+' x '+board.clientHeight);
   for(const el of document.querySelectorAll('#arena,.unit,#inspect,#facts,#score,.transport')){
    if(el.clientWidth&&el.scrollWidth>el.clientWidth+2)
      throw Error('overflow '+el.id+' '+el.className+' at '+innerWidth);
   }
  }
 }
 return [turns,actual.size,hidden.size];
}
"""


def controls(page: Page, report: dict[str, Any]) -> None:
    game = report["games"][0]
    page.select_option("#game", game["draw"]["id"])
    page.click("[data-view=referee]")
    page.click("#restart")
    page.click("#next")
    assert page.input_value("#seek") == "1"
    page.click("#prev")
    assert page.input_value("#seek") == "0"
    page.click("#zoom")
    assert "zoom" in (page.get_attribute("#board", "class") or "")
    page.click("#zoom")
    page.click("#resetMap")
    page.locator("#orders [data-focus]").first.click()
    assert page.is_visible("#inspect")
    page.click("#restart")
    page.select_option("#speed", "4")
    page.click("#play")
    page.wait_for_function("Number(document.getElementById('seek').value)>0")
    if page.locator("#play").inner_text() == "Pause":
        page.click("#play")
    page.locator("#timeline button").last.click()
    start = (len(game["rounds"]) - 1) * 3
    assert int(page.input_value("#seek")) == start
    page.click("#next")
    page.click("#next")
    assert page.is_disabled("#next")
    assert page.locator("#play").inner_text() == "Replay"
    if page.is_enabled("#pair"):
        page.click("#pair")
        assert page.input_value("#game") != game["draw"]["id"]
        page.click("#pair")
        assert page.input_value("#game") == game["draw"]["id"]
    page.click("#restart")
    for view in ("blue", "red", "referee"):
        page.click(f"[data-view={view}]")
        assert page.get_attribute(f"[data-view={view}]", "aria-pressed") == "true"
    page.click("#next")
    page.click("#next")
    href = page.get_attribute("#permalink", "href")
    assert href and "phase=resolve" in href
    page.click("#restart")
    page.evaluate("(href)=>location.hash=href", href)
    page.wait_for_function("document.getElementById('seek').value==='2'")
    page.click("#restart")


def check(page: Page, report: dict[str, Any]) -> None:
    assert page.locator("#game option").count() == len(report["games"])
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        count = contacts = hidden = 0
        controls(page, report)
        for game in report["games"]:
            page.select_option("#game", game["draw"]["id"])
            for view in VIEWS:
                page.click(f"[data-view={view}]")
                n, seen, concealed = page.evaluate(
                    FRAMES, {"rounds": game["rounds"], "perspective": view}
                )
                count += n
                contacts += seen
                hidden += concealed
        print(
            f"{width}x{height} · {len(report['games'])} games · {count} phases · "
            f"{contacts} visible and {hidden} hidden enemy IDs across team views"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Replay HTML with adjacent results.json")
    parser.add_argument("--preview", type=int, help="Emit a base64 JPEG at this width")
    args = parser.parse_args()
    errors: list[str] = []
    with sync_playwright() as runner:
        browser = runner.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": args.preview or 1376, "height": 880})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_default_timeout(6000)
        report = load(page, args.url)
        if args.preview:
            print(base64.b64encode(page.screenshot(type="jpeg", quality=80)).decode())
        else:
            check(page, report)
        browser.close()
    assert not errors, errors


if __name__ == "__main__":
    main()
