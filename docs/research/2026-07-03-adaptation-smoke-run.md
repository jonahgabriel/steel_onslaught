# First adaptation smoke run — opponent-trace exposure

Date: 2026-07-03. Harness: `so run-adaptation` (`steel_onslaught.cli.adaptation`).
Branch: `feat/armor-degrading-pool`. Evidence ticket: `evidence/SO-0003.md`.

This is the **first-ever** execution of the cross-adaptation loop. It is a smoke
run, not a powered experiment: the sample is small (N=5 stub, N=10 qwen35) and
the headline shift is **not** statistically significant at the run's own sample
size. The numbers below are recorded verbatim so a later, larger battery has a
baseline to compare against — do not read them as a proven effect.

## What the harness measures

For each seed the harness runs a match **pair** at the same game seed:

- **control** — pilot A (berserker) and pilot B (sniper) both play blind.
- **adapted** — A is additionally shown B's per-tick decision history (action +
  rationale) from the control match, injected into A's prompt through a
  transparent `OpponentAwareClient` wrapper around the `ProtocolLlmClient` seam.
  No shipped pilot code is edited; the exposure is entirely in the wrapper.

It emits a Wilson-CI win-rate table, an exact-binomial (McNemar-framed) sign test
over the trace-flipped pairs, and a qualitative sample of A's rationale with and
without the trace at shared ticks.

The question under test: **does letting A see B's prior play change A's behavior,
and does it help A win?**

## Results — stub provider (N=5, deterministic control)

```
cross-adaptation: berserker (A) vs sniper (B) via 'stub', n=5 pairs

A win-rate (does seeing B's history change A's play?)
  arm         A-wins  draws  win-rate  95% CI
  control          5      0     1.000  [0.566, 1.000]
  adapted          5      0     1.000  [0.566, 1.000]

paired (McNemar) shift under trace exposure:
  trace-helped=0  trace-hurt=0  concordant=5  p=1.0000

rationale diffs (same tick, A with/without the opponent trace):
  (none — A's actions were identical with and without the trace)
```

The stub is a fixed, deterministic policy, so trace exposure is a no-op by
construction. Its value here is purely as a plumbing check: the loop runs
end-to-end, produces paired ledgers, and the analysis math is exercised. **This
is the harness self-test, not a behavioral result.**

## Results — qwen35 local model (N=10, seeds 200-209, max_ticks=30)

```
cross-adaptation: berserker (A) vs sniper (B) via 'qwen35', n=10 pairs

A win-rate (does seeing B's history change A's play?)
  arm         A-wins  draws  win-rate  95% CI
  control          9      0     0.900  [0.596, 0.982]
  adapted          4      2     0.400  [0.168, 0.687]

paired (McNemar) shift under trace exposure:
  trace-helped=0  trace-hurt=5  concordant=5  p=0.0625
```

Per-pair outcomes (control winner/ticks vs adapted winner/ticks):

| seed | control | ticks | adapted | ticks | outcome |
|------|---------|-------|---------|-------|---------|
| 200  | A       | 12    | B       | 15    | trace HURT A |
| 201  | A       | 15    | draw    | 30    | trace HURT A |
| 202  | A       | 11    | A       | 14    | concordant |
| 203  | B       | 14    | B       | 13    | concordant |
| 204  | A       | 13    | A       | 25    | concordant |
| 205  | A       | 15    | draw    | 30    | trace HURT A |
| 206  | A       | 12    | A       | 21    | concordant |
| 207  | A       | 18    | B       | 15    | trace HURT A |
| 208  | A       | 15    | B       | 24    | trace HURT A |
| 209  | A       | 12    | A       | 10    | concordant |

Aggregate: control A-wins **9/10 (0.900)**, adapted A-wins **4/10 (0.400)**.
McNemar exact binomial: trace_helped=0, trace_hurt=5, concordant=5, **p=0.0625**.

### Direction and magnitude

Every one of the 5 discordant pairs went the **same** way: trace exposure made
the berserker (A) *worse*, never better. The point estimate is a large drop
(0.900 → 0.400). But with only 5 discordant pairs, the exact two-sided sign test
is **p=0.0625 — not significant at α=0.05**. A 5-0 split is the most extreme
result possible at N=5 discordant and still cannot clear the bar; the run is
**underpowered by design** (smoke, not experiment).

### Why the plausible mechanism (not just noise)

The effect is directionally coherent, which is why it is worth recording rather
than dismissing. Adapted matches ran **+44% longer** (avg ticks: control 13.7 vs
adapted 19.7). The berserker archetype wins by *immediate* overwhelming
aggression; feeding it the opponent's trace appears to make it *hesitate*
(deliberate about closing vs firing), which blunts the exact quality its
archetype depends on. The two draws (seeds 201, 205) are adapted matches that ran
to the 30-tick cap without a kill — A stopped closing. This is a hypothesis the
larger battery should test, not a conclusion.

### Timeout confound — refuted

2 LLM calls timed out and fell back to REMAIN. **Both were control, A-side; zero
in the adapted arm.** If anything, timeouts handicapped the *control* arm, so
they cannot manufacture the observed "adapted is worse" direction. The confound
is refuted, not merely noted.

## Rationale diffs (verbatim, A with/without the opponent trace)

```
seed 200 t1: move -> move
    off: Closing distance immediately to bring high-damage shrapnel thrower into optimal range for maximum carnage.
    on : Close to point-blank range immediately to dominate with aggressive firepower.
seed 200 t2: fire_weapon -> fire_weapon
    off: Enemy is within point-blank range and I will unleash devastating fire immediately to overwhelm them.
    on : Enemy is at point-blank range and I must immediately unload with the highest damage weapon to crush them before they can react.
seed 200 t3: fire_weapon -> move
    off: Enemy is within optimal range for immediate close-quarters annihilation and I will not hesitate to unleash hell.
    on : I need to close the distance to point-blank range immediately to unleash maximum firepower.
seed 201 t1: fire_weapon -> fire_weapon
    off: Enemy is within optimal range and I will unleash devastating fire immediately to suppress and destroy them.
    on : Enemy is at optimal range and sensor confidence is high; shrapnel thrower delivers maximum damage at point-blank, embodying the doctrine of immediate, overwhelming aggression.
seed 201 t2: fire_weapon -> fire_weapon
    off: Enemy is in range and I will open fire immediately with the machine gun to deal maximum damage.
    on : Enemy is at optimal range with high sensor confidence, so I must unleash the high-damage shrapnel thrower immediately to crush them before they can react.
seed 201 t3: fire_weapon -> fire_weapon
    off: Enemy is in range and I have a clear shot, so I will unload the high-damage shrapnel thrower immediately to maximize pressure and damage output.
    on : Enemy is at optimal range with high confidence, and the shrapnel thrower delivers maximum damage instantly per doctrine.
```

Note seed 200 t3: the trace flips A's action `fire_weapon -> move` — A breaks off
a shot to reposition. That single action change is the visible edge of the
"hesitation" mechanism above.

## Behavioral divergence (all shared ticks)

Over 131 shared control/adapted ticks for A: **action changed on 32 (24.4%)**,
rationale-only change on 99 (75.6%), identical on 0 (0.0%). Trace exposure
perturbs the *narration* on essentially every tick but only flips the *action*
about a quarter of the time — and those flips concentrated into the losses.

## Ledger evidence (persisted adaptation artifacts)

- stub: 5 seed ledgers (`adapt.seed42..46.sqlite`), **2920** total `events` rows;
  `match_started`/`match_ended`/`victory_declared` = 2 each per seed → both
  matches of every pair completed.
- qwen35: 10 seed ledgers (`adapt.seed200..209.sqlite`), **5826** total `events`
  rows; 20 matches total (control + adapted per seed), all completed.
- qwen35 wall clock: 749s (12.5 min); 664 total LLM calls (control 274 /
  adapted 390 — adapted issues more because matches run longer).

(The smoke ledgers were written to a scratch directory and are not committed;
the counts above are the recomputable evidence. Re-running `so run-adaptation`
regenerates equivalent ledgers.)

## Determinism characterization

The loop is **not** deterministic-replayable under a live LLM: the game engine is
seeded and replayable, but pilot decisions come from a nondeterministic model, so
`rationale` and roughly a quarter of `action` choices vary run-to-run at a fixed
seed. What is stable at a fixed seed: the initial board, the opponent trace fed to
A (it is captured from the *control* match of the same pair), and the event
schema. What varies: A's per-tick action/rationale and therefore match length and
winner. The stub arm is fully deterministic and serves as the replay anchor.

## Bottom line

- The adaptation loop **works end-to-end** (first successful run; stub + live
  local model; paired ledgers persisted).
- Observed signal: giving the berserker its opponent's trace made it **worse**,
  unanimously across 5 discordant pairs (0.900 → 0.400), with a plausible
  "hesitation blunts aggression" mechanism and the timeout confound refuted.
- **This is not a proven effect.** p=0.0625 at N=10 (5 discordant) is
  underpowered. Treat it as a pre-registered hypothesis and a baseline for a
  larger battery (target: enough discordant pairs to clear α=0.05, and a second
  archetype to test whether the "trace hurts aggression" story generalizes or is
  berserker-specific).
