# Follow a round through Freight Exchange

Two pilots submit orders without seeing each other’s choices. The referee waits for
every surviving unit, moves them together, resolves attacks and checks the relays.
**Event flow** lets you stop between those decisions and see which ones counted.

## Explore the complete event chain online

Open the [replay site](https://jonahgabriel.github.io/steel_onslaught/) and press **Play match**.
The timeline spans every round. Pause it, drag to a step or use the arrow keys.
A single step can contain moves from all four units. Selecting one highlights
its place in the group without advancing the clock.

Try [Blue 2’s first hit](https://jonahgabriel.github.io/steel_onslaught/?game=luna&step=29&event=7).
Under **What led here**, follow the selected order, then **Command accepted**.
Follow the lock to the referee. All four orders had to be accepted before the
referee could resolve that round. **Explore full chain** opens the same record
in the workflow graph. **Back to match replay** returns to the selected event.
**Copy link** saves a link to the current step or record.

The match menu also offers **The relay race** and **One cell short**. Compare
the [opening](https://jonahgabriel.github.io/steel_onslaught/?game=opening&node=r4%3Astate)
and [rematch](https://jonahgabriel.github.io/steel_onslaught/?game=rematch&node=r4%3Astate)
at the end of round four. Both are scripted. The Luna game contains recorded
AI orders. The graph can show what a pilot chose and what changed on the board.
It cannot tell us the pilot’s private reasoning.

## Watch a recorded match

From the repository root, with [uv](https://docs.astral.sh/uv/) installed, run

```sh
uv run --frozen so v2
```

Select **Watch 2v2 Luna replay** in the lobby. Move the board’s **Round playback**
slider to **Round 5**, then open **Event flow**. On the default port you can also [open round five directly](http://127.0.0.1:8768/squad-replay?flow=1&round=5).
This recording plays offline. **Watch Luna vs Luna** in the duel lobby starts a
different, live game.

1. Select **Orders** to see both squads’ intended routes. Open **Event details**
   to see the coordinates. Red 2 starts this round with six hull.
2. Press **Play flow** or use the arrows inside the panel to advance one step.
   The board moves all units from that step together. A route can stop early.
3. Select **Fire**. Red 2’s target ended up out of range. Blue 2 landed a hit,
   leaving Red 2 with four hull. Neither squad has earned a relay point.
4. Select **Score** to check the surviving occupants. Both teams finish on zero
   points this round. Close **Event flow** to return to the ordinary replay.

The two small maps show the six-by-six area around each opposing relay. The four
gold squares are its scoring cells. A distance counts horizontal and vertical
squares from the nearest surviving attacker, ignoring obstacles. A unit outside
the inset still appears on the main board.

**Play flow** pauses at the end of the round. The main board’s **Play** control
continues across rounds. A dimmed stage has no events to play. The panel works
with keyboard controls and respects the system’s reduced-motion preference.

## Compare two openings

Build both scripted matches into a new directory, then serve it on loopback.
If the directory already exists and has files, choose another name in both commands.

```sh
uv run --frozen python examples/replay-explorer/build_site.py --rematch-demo --output build/relay-tour
uv run --frozen python -m http.server 8775 --bind 127.0.0.1 --directory build/relay-tour
```

Open [the replay list](http://127.0.0.1:8775/). Open **Event flow · Round 4** for
`replay-demo` and `rematch-demo` in separate tabs. The list order can vary.
Start both at **Orders**. Use the right arrow in the panel to compare step one,
then jump to **Score**. **Link to selection** preserves a step within that local site.

### One cell short

West occupies columns 3 and 4 on rows 9 and 10. Coordinates start at zero in
the top left. Red attacks East and Blue attacks West. Each squad can earn at
most one point per round in these games. A surviving home defender blocks it.

| Round | First match | Rematch |
| --- | --- | --- |
| 4 | Blue 1 goes from (5, 10) to (4, 10). Red 1 enters East. Both score, **1–1**. | Blue stops at (5, 10) and (5, 9). Only Red scores, **1–0**. |
| 5 | Each relay holds two attackers. Each pays one point, **2–2**. | Both blue units arrive. Blue earns one point and Red scores again, **2–1**. |
| 6 | Both reach three in the same round. **Draw, 3–3**. | Both score again. **Red wins, 3–2**. |

The [first setup](../examples/replay-explorer/demo.yaml) and
[rematch setup](../examples/replay-explorer/rematch-demo.yaml) use the same
20 × 20 board and scripted policy. Blue 1 switches from Brawler to Sniper.
The rematch also swaps the competitors’ colors for season tracking. The table
tracks **Red and Blue**, in that order. These two games show where the point
was lost. A loadout comparison across more boards would be needed to judge which
loadout wins more often.

## Follow the evidence

```mermaid
flowchart TD
    A["1 · Starting board"] --> R["Red orders"]
    A --> B["Blue orders"]
    R --> L["2 · Every living unit has an accepted order"]
    B --> L
    L --> M["3 · Resolve each movement step together"]
    M --> F["4 · Resolve attacks and remove defeated units"]
    F --> E["5 · Check East for Red"]
    F --> W["5 · Check West for Blue"]
    E --> S["6 · Apply both awards and check for a result"]
    W --> S
    S --> N["Next board or final result"]
```

Select **Workflow** at a point of interest to inspect its connections. A move
on the board and a point on the scoreboard have different evidence. For example,
the first match’s round-four movement record shows Blue 1 entering West.
The score record identifies the surviving occupant when the referee checked West.
That difference matters if another unit arrives or a unit is removed later in the turn.

**Events** lists individual referee records. **Event flow** groups records
that resolve together. **Match graphs** compares hull and points across rounds.
The [replay builder](../examples/replay-explorer/README.md) checks the saved
orders against the squad workflow before exporting the site. It reconstructs
order locks and resolution IDs. The animation reads those game results and makes
no new pilot calls.

For a new experiment, start with the [squad lab](../examples/squad-lab/README.md).
Keep the rules and starting board fixed, change one input, and check the first
different order before comparing the final scores. Keep generated sites private
when the original cases include pilot receipts or briefing material.
