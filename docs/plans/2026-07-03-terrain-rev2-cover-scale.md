# Terrain Rev 2: cover, scale, match length (design)

> **Status:** design capture (2026-07-03). Supersedes nothing — terrain
> Rev 1 (obstacles-as-walls) just landed; this is the very next iteration,
> driven directly by operator playtesting.
> **Operator directives (2026-07-03):**
> > "matches should be longer"
> > "make the board bigger — mechs are too close"
> > "obstacles are too tight; they should be used for cover, not blocking
> > mech movement"

## 1. Obstacles become COVER, not walls

**Current behavior (verified against source, this branch):**

- **Movement:** `MovementReducer` treats obstacle cells as hard-blocked —
  landing on one raises `ReducerError("obstacle_blocked: ...")`
  (`src/steel_onslaught/reducers/movement.py:201-204`). The live runner never
  emits such a move: it walks a path around terrain, falling back to
  `greedy_sidestep` (`src/steel_onslaught/match/geometry.py:107-155`,
  wired at `src/steel_onslaught/match/runner.py:509-522`) whenever the direct
  Chebyshev step is blocked. `blocked_directions`
  (`src/steel_onslaught/match/geometry.py:91-104`) is the pilot-facing
  awareness of which king-moves are walled off.
- **Line of sight / shooting:** `line_of_sight_clear`
  (`src/steel_onslaught/match/geometry.py:79-88`) walks the Bresenham
  interior between attacker and target; any obstacle cell strictly between
  them makes LOS false. The weapons reducer wires this at
  `src/steel_onslaught/match/runner.py:598` and, when LOS is false, resolves
  `hit_probability=0.0` with a first-class
  `SOWeaponMissReason.BLOCKED_BY_TERRAIN`
  (`src/steel_onslaught/reducers/weapons.py:32,41-42`) — a full auto-miss,
  never a partial one. `stub.py`'s heuristic pilots already reason about this
  in prose ("a blind shot slams into cover as an honest
  `blocked_by_terrain` miss") — but mechanically it's a binary wall, not
  graduated cover.

**New model:**

- **Movement through obstacle cells is ALLOWED.** Drop the
  `obstacle_blocked` invariant and the sidestep-routing path for movement.
  **Decision: entering an obstacle cell costs +1 tick of clamber**, applied
  the same way pressure/speed already gate move legality — texture, not a
  hard stop. Mechs no longer path *around* cover; they can commit to going
  *through* it at a cost.
- **LOS through obstacle cells takes an ACCURACY PENALTY, not an auto-miss.**
  Replace `BLOCKED_BY_TERRAIN`'s 0.0-probability short-circuit with a
  graduated penalty proportional to covered-cell count along the Bresenham
  interior, capped (exact curve is a balance-pass follow-on, not fixed here).
  New contract field: **`cover_penalty`** — additive payload evolution, done
  the honest way per the `0f2d575` recipe already established for this repo:
  fixtures + TS mirror + pinned tests land together with the reducer change,
  no silent schema drift.
  - `SOWeaponMissReason.BLOCKED_BY_TERRAIN` retires as a hard-miss reason;
    misses through cover fold into the normal probability roll with the
    penalty applied, same as range/lock-confidence penalties already do
    (`resolve_hit_probability`, `src/steel_onslaught/reducers/weapons.py`).
  - **Sensor confidence degrades through cover** — the existing lock/track
    confidence channel (`ModelSOPilotObservation` terrain awareness,
    `src/steel_onslaught/pilots/schemas.py:161`, "the one spatial fact cover
    play needs") picks up the same covered-cell count as an input, so a
    contested shot through cover is both less likely to hit and less
    confidently locked — one signal, two consumers.
- **Pilot doctrine flips from path-around to COVER-SEEKING.** Today's
  heuristics treat obstacles as routing obstructions to detour past
  (`greedy_sidestep`, `blocked_directions`); Rev 2 heuristics must treat them
  as a resource to stand *in/behind*. Persona split, consistent with the
  already-documented doctrine divergence in `stub.py`: the berserker ignores
  cover and charges through it (clamber cost accepted, spray-through
  rationale already exists in prose — `stub.py:230`); the sniper actively
  hugs cover, biasing toward covered firing positions rather than the open
  standoff line. Both personas need a new cover-seek rule added to their
  decision trees.
- **The "mechs glide through walls" render artifact becomes correct
  behavior.** Because movement no longer blocks on obstacle cells, sprites
  visually crossing terrain — previously a bug to fix — is now the accurate
  render of allowed clamber-through movement. The only remaining render debt
  is **adjacent-sprite de-overlap** (two mechs occupying/passing through the
  same cluster reading as a legible pair, not a merged blob) — scoped
  separately from this doc, tracked as Wave item "Terrain & scale rework."

## 2. Board scale

Arena size and layout are contract data
(`contracts_data/arenas/foundry.yaml`), not code. Current `foundry` arena,
verified from source:

- `size: 40`, `spawn_a: {x: 3, y: 3}`, `spawn_b: {x: 36, y: 36}` (true
  opposite corners on the main diagonal).
- 16 `rects` entries (a central block, a broken cross of 4 wall arms, and 12
  pillar-cluster pairs under dihedral symmetry) resolving to **162 obstacle
  cells** — per the file's own header comment, "Coverage is ~10% of the
  floor" — laid out as continuous walls/corridors (arms 6-8 cells long,
  a solid 2x2 core block) rather than discrete cover clusters.

**Rev 2 target:**

- Grow `foundry` to **~60x60**, spawns widened proportionally so the two
  mechs start meaningfully farther apart (today's 3,3/36,36 diagonal at
  size 40 already spans ~46 cells Chebyshev; the wider board should preserve
  or grow that separation relative to weapon ranges, not just scale
  cosmetically).
- Obstacle layout becomes **sparse cover clusters** — 2-4 cell clumps with
  open lanes between them — replacing the current wall-arms/corridor
  geometry. This follows directly from §1: once obstacles are cover instead
  of walls, there's no mechanical reason to keep them as continuous
  blocking geometry; clusters read visually as cover and don't create
  movement chokepoints that no longer exist anyway.
- Dihedral symmetry (reflection across the main diagonal + 180° rotation
  about center) stays a hard constraint — `tests/contracts/test_arena.py`
  already enforces it and Rev 2 must keep passing it.

**CRITICAL frontend fix:** `ArenaView.tsx` hardcodes
`export const GRID_CELLS = 40` (`frontend/src/views/ArenaView.tsx:23`), used
for the viewBox, grid lines, sector markers, and cell-to-percent conversion.
The `MATCH_STARTED` payload already carries the arena's `size` field
(`frontend/src/types.ts:654`, `rejectUnknown(record, ["arena_id", "size",
"spawn_a", "spawn_b", "obstacles"], ...)`), so this is a wiring gap, not a
missing contract field. Fix: `ArenaView` must read `arena.size` from the
`MATCH_STARTED` payload at fold time and use it everywhere `GRID_CELLS` is
used today, **falling back to 40 for pre-terrain ledgers** — an existing
test already exercises that no-`arena`-field case
(`frontend/src/__tests__/ArenaView.test.tsx:155`, "renders no obstacles for
a pre-terrain match_started") and must keep passing.

Sprite/cell ratio worsens as cells shrink relative to a bigger grid (each
mech occupies a smaller fraction of the viewBox) — the adjacent-sprite
de-overlap work from §1 rides this same round rather than landing twice.

## 3. Match length

**Target:** median 40-60 ticks per match. **Current baseline (operator-cited
playtesting figure):** median 14-23 ticks, matches ending by destruction well
before terrain or positioning matter much.

**Levers — all contract data, no new mechanics:**

- **Board scale** (§2): more distance to close before weapons range in.
- **Cover misses** (§1): the accuracy-penalty-through-cover model directly
  extends time-to-kill versus today's binary hit/auto-miss split, without
  touching weapon contracts.
- **Chassis HP**, only if the above two levers don't hit the target band —
  current `base_hp` is 60 (light scout) / 100 (medium hunter) / 160 (heavy
  ironclad) (`contracts_data/chassis/*.yaml`). Treated as a last-resort dial,
  not a first move, since HP inflation is the crudest way to extend a match
  and doesn't add texture the way board scale and cover do.

**Build-round verification bar** (must be demonstrated, not just argued,
before this round is called done):

- Median match length >= 35 ticks across a recorded multi-match set.
- Both mechs fire >= 3x per match (rules out one-sided stomps as the source
  of any length increase).
- Cover-penalty occurrences > 0 in the ledger (proves the new mechanic is
  actually exercised, not just present in contracts).
- Screenshots prove spacing and cover read correctly *visually* — per this
  repo's standing rule that display fixes need rendered-output proof, not
  just passing tests.

### 3.1 Measured outcome + W-R revision (2026-07-04)

> Per the mechanic-measurement doctrine (§3 of the mechanic-measurement
> design: measurement that contradicts the doc means the DOC is revised,
> citing the experiment id). This subsection records what the pre-registered
> batteries actually found and the resulting rebalance.

**The "longer matches" intent SURVIVED measurement; the "more maneuver" intent
was FALSIFIED** — experiment **`terrain_rev2_intent_v1`** (100 seed-and-side
matched pairs vs the pinned pre-rev-2 checkout `fa674e7`;
`docs/research/2026-07-03-terrain-rev2-intent-verification.md`):

- Match length ROSE 24 → 35.5 median (100/100 pairs up, p≈1.6e-30), clearing
  the ≥35 bar — but the 40-60 TARGET band was NOT reached (only 18/100).
- Movement-per-match FELL 34 → 11 (100/100 pairs DOWN). Rev-2 bought length by
  killing mobility: obstacles-as-translucent-cover let mechs stand and shoot
  *through* cover instead of repositioning for a clean lane. The original "more
  maneuver" prose above is therefore struck for this ruleset — cover as shipped
  trades maneuver for through-cover attrition.

Companion finding, **`persona_balance_rev2_v1`**
(`docs/research/2026-07-03-persona-balance-rev2.md`): at 3.5× HP the HULL, not
the persona, was the dominant axis (matched-light berserker crushed sniper
0.995; sniper-vs-opportunist was a 200/200 zero-fire stalemate).

**W-R rebalance (2026-07-04; `terrain_rebalance_intent_v1`,
`persona_balance_rebalance_v1`;
`docs/research/2026-07-04-wr-rebalance-results.md`)** acted on all three
findings with dials only (the hashed contract schema unchanged):

- **Cover ceiling** `COVER_PENALTY_CAP` 0.75 → 0.60 so a dug-in camper is no
  longer near-unhittable, plus a shoot-and-scoot / passive-engagement-floor
  doctrine. This FIXED the matched berserker-vs-sniper degeneracy
  (0.995 → 0.485 balanced) and BROKE the stalemate (200/200 draws → 175
  decisive), and recovered movement in the asymmetric arms (21-58) — but NOT in
  the symmetric matched-light brawl (still 11): equal speed + an always-ready
  weapon make the stationary point-blank trade the equilibrium there, and only
  a mechanical movement-since-last-fire accuracy bonus (deferred — it needs
  runner fire-resolution state that collided with the in-flight card-register
  lane) lifts it.
- **HP re-derived from the new length reality: 3.5× → 3.0×** (60/100/160 →
  180/300/480). The 3.5× LAST-RESORT dial above was justified only while
  cover-camping attrition was the sole length source and it still only reached
  a 35.5 median. With the rebalance adding length (longer balanced fights + the
  broken stalemate running to a decision), the SAME matched-light matchup ran a
  47-tick median at 3.0× — **finally inside the 40-60 target band** this section
  set, with the ≥35 bar kept at a wide margin. HP no longer has to carry the
  whole length budget, so the crudest lever comes back down.
- **Honest residual:** the opportunist is now the underpowered persona (loses
  to both berserker and sniper) — the next balance target. The stalemate hid
  it; breaking the stalemate exposed it.

## 4. Sequencing

Runs immediately after the in-flight Wave 1 gate closes, **before** the
frontier-provider wave — the operator is actively playtesting against the
current build and this feedback is live, not queued. Cross-reference: the
card system's Phase 3 heat-market drafting
(`2026-07-03-card-system-design.md`) explicitly wants longer matches as its
runway (more round boundaries = more draft/trash opportunities per match),
so this terrain/scale round is a soft prerequisite for that work reading
well, though not a hard contract dependency.
