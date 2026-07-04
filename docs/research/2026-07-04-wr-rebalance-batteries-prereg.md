# W-R rebalance batteries — PRE-REGISTRATION (SO-0010)

> **Honesty status:** this document + the two experiment contracts
> (`terrain_rebalance_intent_v1.yaml`, `persona_balance_rebalance_v1.yaml`) are
> committed BEFORE the first ledger event of either official battery. The fair
> band and every decision rule below are fixed here; the results doc
> (`2026-07-04-wr-rebalance-results.md`) reports against them without editing
> them. Amendment of a registered experiment is mechanically refused
> (`battery/registration.py`); a changed rule is a new experiment id.

Date: 2026-07-04. Runner: `so battery` at HEAD (the W-R dial commit). Personas
are the deterministic `llm/stub.py` doctrine tables — **zero network, zero
metered LLM calls** (the `llm_calls` figure in the battery summary is
deterministic stub-client calls). Both batteries are seed-matched side-swapped.

## What changed (the three W-R levers)

Baseline evidence this wave acts on (all pre-registered, independently
recomputed — see the handoff and the two rev-2 research docs):

1. **Mobility collapse** — `terrain_rev2_intent_v1`: movement fell 34 -> 11 per
   match (100/100 pairs), matches got longer by *standing and shooting through
   cover*, not by maneuver.
2. **Hull dominance** — `persona_balance_rev2_v1`: the 3.5x HP dial dominated
   persona outcomes; matched-light berserker crushed sniper 0.995.
3. **Passive stalemate** — `persona_balance_rev2_v1`: sniper-vs-opportunist was
   200/200 zero-fire draws (47,400 / 47,600 decisions were REMAIN).

### Lever 1 — mobility: cover-cap + shoot-and-scoot doctrine (decision memo)

**Chosen minimal set:** (a) lower the deep-cover accuracy ceiling
`COVER_PENALTY_CAP` 0.75 -> 0.60 (`reducers/weapons.py`); (b) revise the stub
sniper doctrine from *camp-the-covered-cell* to *shoot-and-scoot* — it holds
still only to take an actual shot and otherwise repositions (flanks toward a
clean lane / kites) instead of `remain`-ing beside cover.

**Why this set, and NOT the movement-since-last-fire accuracy bonus.** The
cleanest mechanical "reward repositioning" lever named in the plan is a
per-shot bonus for a shooter that moved since its last fire. Implementing it
requires threading shooter-movement state (last-move / last-fire tick) onto
`ModelSOMechRuntimeState` AND into the runner's fire resolution
(`match/runner.py`, the `resolve_hit_probability` call site). During this
parallel wave that file carries ~370 lines of un-landed card-register work
(W-F1); staging it would capture a sibling lane's in-flight change, which the
parallel-lane protocol forbids. So the mechanical movement-bonus is **DEFERRED**
(tracked as a W-R follow-up), and the mobility lever is delivered via the two
dials above, both of which live in files this lane owns cleanly
(`reducers/weapons.py`, `llm/stub.py`).

**Honest expectation, pre-declared:** the deferred bonus is the lever that
would most directly lift movement in the *symmetric matched-light* brawl, where
both mechs have equal speed and an always-ready weapon (machine_gun cooldown 1)
— a running battle is impossible there (kiting at equal speed = never firing =
losing), so the stationary point-blank trade is the rational equilibrium and
its movement floor is set by the approach, not combat. The cover-cap + doctrine
levers are expected to recover movement in the *asymmetric* matchups (where a
kiter can hold range) but NOT in the symmetric berserker-vs-sniper arm. This is
stated before the run so a low symmetric-arm movement number is not re-narrated
after the fact.

### Lever 2 — HP re-derivation: 3.5x -> 3.0x (decision memo)

The 3.5x dial was a declared LAST RESORT, pulled when cover-camping attrition
was the only length source and it still only reached a 35.5-tick matched-light
median (clearing the >=35 bar, never the 40-60 target band). Levers 1 and 3 add
two more length sources (longer *balanced* fights + the broken stalemate now
runs to a decision), so HP no longer has to carry the whole length budget.
Re-derived DOWN to 3.0x (60/100/160 -> 180/300/480) to center the matched-light
median inside the 40-60 target band rather than overshoot it, keeping the >=35
bar with margin. Value chosen from scratch probes (development tuning); the
official battery is the confirmation run at the committed value.

### Lever 3 — passive engagement floor (decision memo)

Both passive stub doctrines (sniper, opportunist) held an overwatch that waited
for a detection that never came (spawn separation exceeds sensor range). Added
an ENGAGEMENT FLOOR (`_ENGAGEMENT_FLOOR_TICK = 4`): after 4 ticks with no
contact, a passive persona stops camping and advances to force contact. Kept
low so contact is guaranteed inside the tick cap; non-zero so the opening
overwatch beat still reads. The floor parses the elapsed tick already present
in the serialized observation (`YOUR MECH (tick N)`) — no new observation
field, no hashed-surface growth.

## Pre-declared fair band (matched-hull persona pairs)

The three **matched light-scout** arms (`bers_vs_snip_light`,
`bers_vs_opp_light`, `snip_vs_opp_light`) differ only in the pilot's decision
table, so a fair matchup's true subject win rate should plausibly sit near 0.5.

- **IN the fair band** iff the decisive-cell subject win-rate 95% Wilson CI
  **intersects [0.40, 0.60]** AND decisive_n >= 40 (not a stalemate).
- **OUT of the fair band** iff the CI is disjoint from [0.40, 0.60]
  (IMBALANCED / DEGENERATE) OR decisive_n < 40 (STALEMATE-DEGENERATE).

The asymmetric-hull arm `bers_light_vs_snip_heavy` is NOT held to the band
(different hulls — imbalance is expected); it is measured for regression only.
This band is principled (a genuinely balanced pair's ~0.5 rate has a ~±0.07
CI at n=200, which intersects [0.40,0.60]) and is fixed here before the run.

## Exit criteria (each PASS/FAIL reported against the committed rules)

1. **Balance:** NO matched-hull persona pair is OUT of the fair band above.
2. **Mobility without length regression:** on the terrain arm
   (`terrain_rebalance_intent_v1`), the median match length stays >= 35 ticks
   (Wilson-lower-bound rule as in `terrain_rev2_intent_v1`) AND movement-per-
   match recovers toward the rev-1 level (~34) relative to the rev-2 baseline
   (11). "Recovers toward" is reported as the movement median per arm vs the 11
   floor and the 34 reference — a directional, honestly-bounded claim, not a
   threshold, because the symmetric-arm expectation above is pre-declared low.
3. **W-B bar holds:** terrain-arm median >= 35 ticks, both mechs fire >= 3x per
   match (min-per-mech-fires > 0 in every match), and cover-penalty rows > 0.

## Decision rules for the persona bands (per arm)

Using the decisive-only Wilson 95% CI (same machinery as
`persona_balance_rev2_v1`): BALANCED (CI intersects [0.40,0.60], decisive_n>=40),
IMBALANCED (CI disjoint from [0.40,0.60]), FULLY DEGENERATE (CI upper < 0.05 or
lower > 0.95), STALEMATE-DEGENERATE (decisive_n < 40, i.e. draw-dominated).

## Adaptation re-test trigger (pre-declared)

If `persona_balance_rebalance_v1` yields a NON-DEGENERATE matched-hull matchup
(both arms win sometimes — BALANCED or merely IMBALANCED but decisive_n>=40 and
CI not pinned to a 0/1 wall), the powered-adaptation hypothesis re-test from
`2026-07-03-adaptation-powered-replication.md` is dispatched on it (N=30 pairs,
local qwen35, free). If NO non-degenerate matched-hull matchup emerges, that is
itself the registered finding and the re-test is skipped with the evidence.

## Iteration budget (pre-declared)

Dials were tuned on scratch probes during development (legitimate — the hashed
schema never changed). The official batteries are the confirmation run. Per the
wave rule: if a lever overshoots or misses, ONE re-tune + re-run under NEW
experiment ids is allowed; a second miss stops and reports the honest split
verdict rather than dial-twiddling to a green.
