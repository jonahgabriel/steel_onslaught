# W-R rebalance batteries — RESULTS (SO-0010)

Date: 2026-07-04. Runner: `so battery` at the pre-registration commit
`819023c` (the W-R dial commit). Deterministic `llm/stub.py` personas — **zero
network, zero metered LLM calls** (the `llm_calls` columns are stub-client
calls). Pre-registration:
[`2026-07-04-wr-rebalance-batteries-prereg.md`](2026-07-04-wr-rebalance-batteries-prereg.md)
— the fair band and every decision rule were fixed there before either run.

**Pre-registration honesty evidence.** The prereg doc + both experiment
contracts + the dial commit `819023c` were committed 2026-07-04T16:27:50Z. The
first ledger event was 16:28:32.9Z (terrain) / 16:28:43.8Z (persona) — ~43-53s
later. Both batteries ran to `stop_reason=target_n_reached`, full universes
(terrain 100 matches = 50 seeds x 2 sides; persona 800 = 100 seeds x 4 arms x 2
sides), zero failures. Machine summaries committed alongside:
`2026-07-04-wr-rebalance-{terrain,persona}.summary.json` (quality metrics) and
`…-{terrain,persona}-battery.summary.json` (win-rate projection).

## Headline

**A measured SPLIT, reported against the pre-registered exit criteria.** The
two headline defects the wave targeted are FIXED — the matched-hull
berserker-vs-sniper degeneracy (0.995 → **0.485, BALANCED**) and the
sniper-vs-opportunist zero-fire stalemate (200/200 draws → **175/200 decisive**,
movement 1 → 58). HP was re-derived 3.5× → 3.0×, landing the matched-light
median at **47 ticks — inside the 40-60 target band** the rev-2 3.5× dial never
reached (it stalled at 35.5). But breaking the stalemate **revealed the
opportunist as the underpowered persona**: it now loses to both the berserker
(1.000) and the sniper (0.909), so two of three matched-hull pairs are OUT of
the fair band. And movement recovered in three of four arms (21-58) but NOT in
the symmetric point-blank brawl (11) — exactly as pre-declared, because the
clean mechanical fix (movement-since-last-fire bonus) was deferred (runner
collision with the in-flight card-register lane).

## Results — persona_balance_rebalance_v1 (800 cells, subject = loadout_a)

| arm | W-L-D | win_rate | 95% Wilson CI | decisive_n | draw rate | ticks med | move/match | pre-registered band |
|---|---|---|---|---|---|---|---|---|
| bers_vs_snip_light | 97-103-0 | **0.485** | [0.417, 0.554] | 200 | 0.000 | 47 | 11 | **BALANCED (in-band)** |
| bers_vs_opp_light | 200-0-0 | 1.000 | [0.981, 1.000] | 200 | 0.000 | 54 | 27 | FULLY DEGENERATE (berserker) |
| snip_vs_opp_light | 159-16-25 | 0.909 | [0.857, 0.943] | 175 | 0.125 | 64 | 58 | IMBALANCED (sniper) |
| bers_light_vs_snip_heavy | 0-200-0 | 0.000 | [0.000, 0.019] | 200 | 0.000 | 32 | 21 | FULLY DEGENERATE (heavy hull; asymmetric — not held to the band) |

Baseline (`persona_balance_rev2_v1`, same seeds, rev-2 dials) for each row:
bers_vs_snip 0.995 FULLY DEGENERATE; bers_vs_opp 0.970 IMBALANCED;
snip_vs_opp 200/200 STALEMATE (0 decisive); bers_light_vs_snip_heavy 0.000.

## Results — terrain_rebalance_intent_v1 (100 cells; the ≥35 / target-band gate)

| arm | W-L-D | win_rate | 95% CI | ticks med [95% CI] | move/match | min per-mech fires | 40-60 band |
|---|---|---|---|---|---|---|---|
| rebalance_foundry | 51-49-0 | 0.510 | [0.413, 0.606] | 47 [43, 50] | 11 | 24 | **IN band** |

rev-2 baseline: median 35.5 (≥35 bar cleared, target band NOT reached, 18/100);
berserker win 1.000. rev-1 reference (pinned fa674e7): median 24, movement 34.

## Exit-criteria evaluation (against the committed rules)

1. **Balance — FAIL (honest miss, documented not dial-twiddled).** One of three
   matched-hull pairs is IN the fair band (bers_vs_snip 0.485). Two are OUT:
   bers_vs_opp (berserker 1.000) and snip_vs_opp (sniper 0.909). The failure is
   a *revealed* imbalance, not a regression: the rev-2 stalemate hid that the
   opportunist is the weakest of the three personas — breaking the stalemate
   exposed it. The single most-cited baseline defect (matched berserker crushes
   sniper 0.995) is FIXED.
2. **Mobility without length regression — MIXED (as pre-declared).** Terrain
   median 47 ≥ 35 ✓ (Wilson lower bound 43 > 35), and 47 lands inside the 40-60
   target band. Movement recovered in three of four persona arms (bers_vs_opp
   27, snip_vs_opp 58, bers_light_vs_snip_heavy 21) but stayed at the
   approach-only floor (11) in the symmetric bers_vs_snip / terrain arm — the
   pre-declared outcome, since equal speed + an always-ready weapon
   (machine_gun cooldown 1) make the stationary point-blank trade the rational
   equilibrium there and only the deferred movement-since-last-fire mechanical
   bonus would lift it.
3. **W-B bar — PASS.** Terrain median 47 ≥ 35; both mechs fire ≥ 3× every match
   (min per-mech fires 24); cover-penalty rows > 0 (cover exercised on every
   through-cover shot).

**Verdict:** levers 1-3 landed and are measured; the HP re-derivation and the
stalemate break fully succeeded; the persona-balance exit criterion is a
partial (1/3 matched pairs balanced) with a clean root cause — **the
opportunist is now the underpowered persona, the next balance target.** Per the
wave's anti-overfitting rule, dials were NOT twiddled further to force a green
(fixing bers_vs_opp by nerfing the berserker would un-fix the now-balanced
bers_vs_snip — a coupled whack-a-mole); the honest split is reported instead.

## Adaptation re-test (trigger MET; qwen35 execution deferred)

The pre-registered trigger fired: `bers_vs_snip_light` is non-degenerate
(0.485, both sides win). Pre-registration + stub validation:
[`2026-07-04-wr-adaptation-retest-prereg.md`](2026-07-04-wr-adaptation-retest-prereg.md).

- **Stub validation (deterministic, N=30 pairs, seeds 6000-6029):** berserker
  (A) control win-rate **0.533 [0.361, 0.698]** vs the rev-2 baseline's **0/30**
  — the rebalance produced the FIRST testable berserker-vs-sniper matchup. The
  stub ignores the trace (0 discordant, p=1.0), as designed — this validates
  the harness + confirms non-degeneracy, it does not test the hypothesis.
- **qwen35 LLM arm — DISPATCH-READY, execution DEFERRED (honest, with
  evidence).** The harness reaches the endpoint (`/v1/models` → Qwen3.6-35B-A3B
  healthy; a direct chat completion returns in ~1.9s) but the current build is
  a REASONING model that emits chain-of-thought per call, so full per-pilot
  decisions exceed the client's per-call timeout (connectivity smoke: every
  call `LLM call failed: timed out`). An N=30 run (60 matches × ~40 calls) is
  timeout-prone and potentially many hours — not completable in this wave's
  window without a fallback-contaminated ledger that would fail the >10%
  invalidation rule. The re-test is registered as the immediate next step for a
  session with a clear/tuned endpoint (disable thinking or raise the client
  timeout); it is NOT faked or half-run here.

## Honest caveats

- **Stub personas, not LLM personas.** These are the deterministic doctrine
  tables. The win/balance numbers describe the stub doctrines under the new
  dials; an LLM-pilot population can differ (the exemplar work found the
  heuristic and LLM berserker populations are opposite — never pool them).
- **The matched-arm movement floor (11) is a structural property**, not a
  measurement artifact: movement is literally constant across all 100 cells
  (zero variance), the same signature the rev-2 baseline had. Cover
  translucency (shoot-through, per `terrain_rev2_intent_v1`) is the root cause;
  no dial reachable from this lane cures it — only a mechanical reward for
  moving does, and that is deferred.
- **The `bers_light_vs_snip_heavy` arm stays 0/200** — the hull asymmetry still
  dominates persona doctrine (the rev-2 finding replicates). Its median (32)
  dips below 35, but it is the degenerate asymmetric arm (fast one-sided kill),
  not the matched-light ≥35 gate (which is 47).
- Battery ledgers + adaptation ledgers live in local scratch
  (`/tmp/so-wr/…`) per the SO-0003+ convention; the committed contracts + the
  pinned dial commit regenerate equivalent ledgers, and every committed number
  is recomputable from the summaries + raw events.

## Ledger evidence

- terrain: one battery ledger, 89,781 events / 100 matches, first event
  16:28:32.9Z. persona: 702,451 events / 800 matches, first event 16:28:43.8Z.
  Both `stop_reason=target_n_reached`, universes exactly the committed
  arms×seeds×sides sets.
- Adaptation stub: 30 pair ledgers (60 matches), seeds 6000-6029, in
  `/tmp/so-wr/adapt/stub`.
