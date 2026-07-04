# Powered adaptation replication on terrain rev-2 — opponent-trace exposure

Date: 2026-07-03 (LLM arm completed 2026-07-04T00:44Z). Harness:
`so run-adaptation` (`steel_onslaught.llm.adaptation`). Scratch checkout pinned
at `105980093b3a2878c82a3d8f6ff523d25803b318` ("evidence(SO-0004): W-B terrain
rev-2 independent verification"), run in a detached scratch worktree.
Pre-registration:
[`2026-07-03-adaptation-powered-replication-prereg.md`](2026-07-03-adaptation-powered-replication-prereg.md)
(committed alongside this report), written 2026-07-03T23:08Z, before any
LLM-arm match ran.

**This is a replication on a NEW ruleset, not a pooled extension of the smoke
run.** The rules changed between the 2026-07-03 smoke run
(`docs/research/2026-07-03-adaptation-smoke-run.md`) and this study: terrain
rev 2 turned obstacles into graduated cover (not walls), grew the board
40x40 → 60x60, multiplied base HP ×3.5, and stretched natural match length to
31–46 ticks (SO-0004). Smoke-run data and this study's data must not be pooled
into one test, and none were.

## Headline

**The smoke run's effect neither replicated nor reversed — the win/loss channel
it was measured on no longer exists on terrain rev-2.** The berserker (A) won
**0 of 30** control matches and **0 of 30** adapted matches (sniper B won all 60
by mech destruction; zero draws, zero timeout-cap endings). With zero discordant
pairs the pre-registered exact sign test returns **p = 1.0** and the decision
rule fails to reject H0 — but the honest reading is stronger than "no effect
detected": the matchup itself flipped. On the old ruleset the blind berserker
beat the sniper 9/10; on rev-2 it loses every time, in both arms, and the
deterministic stub agrees (0/200 stub pairs, also all-B). A hypothesis of the
form "trace exposure REDUCES A's win rate" is untestable when A's baseline win
rate is 0 — there is nothing left to reduce. The floor saturation is a property
of the new ruleset's berserker-vs-sniper balance, not of the adaptation
mechanism.

What survives at reduced strength is the *behavioral* signature: trace exposure
still perturbs A's play (action changed on 14.8% of shared ticks; adapted
matches ran ~2 ticks longer on average, longer in 19/30 pairs), but the
smoke run's dramatic +44% match-length inflation shrank to +4.5%.

## Provenance note (deviation from a clean single-session run)

The pre-registration, stub validation, and LLM blocks 1–2 were launched by an
earlier session of this same workflow; that session's controller died (API
overload) but its detached runner script in the scratch directory survived
and kept executing the pre-registered plan. This session found the run
mid-block-2, verified the pinned checkout, overlay, pre-registration integrity
(written before any LLM match), and block-1 outputs, then monitored the
remaining blocks to completion and performed the pooled analysis. Nothing was
re-run, dropped, or added relative to the pre-registered plan; killing and
restarting the healthy in-flight run would have doubled qwen35 usage for zero
integrity gain. All 30 pre-registered pairs completed with exit 0.

## Pre-registered design (see the companion prereg doc for full text)

- **H1 (directional, from the smoke run):** opponent-trace exposure reduces the
  berserker's win rate vs control on terrain rev-2.
- **Arms:** per seed, control (A berserker vs B sniper, both blind) then
  adapted (same seed; A additionally sees B's per-tick decision trace from the
  control match via the `OpponentAwareClient` prompt injection; B unchanged).
- **N = 30 pairs (60 LLM matches)**, seeds **300–329**, disjoint from the smoke
  run (200–209) and SO-0004 (9101–9116). Run as 3 sequential invocations of 10
  (seeds 300–309 / 310–319 / 320–329) purely for crash resilience; the harness
  has no N cap.
- **Provider:** qwen35 only (`Qwen3.6-35B-A3B`, vLLM, endpoint from the
  gitignored local overlay; verified healthy via `/v1/models` before
  pre-registration and again before pooling). Concurrency 1 throughout.
  deepseek and qwen27 untouched — the scratch overlay does not even declare
  them, so any request would have failed closed.
- **max_ticks = 120** (pre-registered deviation from the smoke run's 30): rev-2
  natural match length is 31–46 ticks, so the smoke cap would convert the
  hesitation mechanism under study into truncation draws. 120 matches the
  SO-0004 battery config. (In the event, the longest match ran 80 ticks — the
  cap never bound.)
- **Loadouts:** CLI defaults, same as the smoke run —
  A `contracts_data/loadouts/example_aggressive_light.yaml`,
  B `contracts_data/loadouts/example_predictive_heavy.yaml`.
- **Decision rule:** two-sided exact binomial sign test on pooled discordant
  pairs (repo `steel_onslaught.learning.stats.exact_binomial_sign_test`),
  reject H0 at p < 0.05; effect reversal or vanishing reported as headline.

## Stub validation pass (pipeline check, not hypothesis-bearing)

`--provider stub --n-matches 200 --seed 5000 --max-ticks 120`:

```
A win-rate: control 0/200 (CI [0.000, 0.019]), adapted 0/200 — identical
paired: trace-helped=0 trace-hurt=0 concordant=200 p=1.0000
behavior: 7,956 shared A ticks, action_changed=0, rationale_only=0, identical=7,956
```

The deterministic stub produced bit-identical A decision streams with and
without the trace across all 200 pairs — the pairing, ledger persistence,
McNemar framing, and Wilson math all behave at scale. It also establishes,
independently of any LLM, that **rev-2 flipped this matchup**: the stub
berserker-vs-sniper record went from 5/5 A-wins on the old ruleset (smoke run)
to 0/200 on rev-2 (mean 39.8 ticks).

## Results — qwen35 (N = 30 pairs, seeds 300–329, pooled per prereg)

Recomputed directly from the 30 sqlite ledgers (not harness stdout) by a
pooled-analysis script in the scratch directory; per-invocation harness
reports in the scratch logs (`qwen35-block{1,2,3}.log`) agree (each block:
0/10 both arms, p=1.0).

```
A win-rate (does seeing B's history change A's play?)
  arm         A-wins  draws  win-rate  95% Wilson CI     ticks mean/median
  control       0/30      0     0.000  [0.000, 0.114]    44.0 / 42.0
  adapted       0/30      0     0.000  [0.000, 0.114]    46.0 / 44.5

paired (McNemar) shift under trace exposure:
  trace-helped=0  trace-hurt=0  concordant=30  exact two-sided p=1.0000
```

All 60 matches ended `last_mech_standing` with winner `player.b` — no draws, no
max-tick endings (tick range 21–80, cap 120).

### Per-pair outcomes (control ticks vs adapted ticks; all winners = B)

| seed | ctrl | adpt | Δ | seed | ctrl | adpt | Δ | seed | ctrl | adpt | Δ |
|------|------|------|-----|------|------|------|-----|------|------|------|-----|
| 300 | 45 | 57 | +12 | 310 | 64 | 64 | 0 | 320 | 46 | 46 | 0 |
| 301 | 50 | 41 | −9 | 311 | 63 | 43 | −20 | 321 | 46 | 45 | −1 |
| 302 | 27 | 42 | +15 | 312 | 41 | 44 | +3 | 322 | 40 | 61 | +21 |
| 303 | 49 | 58 | +9 | 313 | 58 | 38 | −20 | 323 | 60 | 63 | +3 |
| 304 | 36 | 40 | +4 | 314 | 30 | 21 | −9 | 324 | 43 | 30 | −13 |
| 305 | 39 | 43 | +4 | 315 | 32 | 34 | +2 | 325 | 54 | 48 | −6 |
| 306 | 37 | 64 | +27 | 316 | 49 | 34 | −15 | 326 | 24 | 51 | +27 |
| 307 | 34 | 37 | +3 | 317 | 40 | 49 | +9 | 327 | 36 | 47 | +11 |
| 308 | 80 | 42 | −38 | 318 | 58 | 66 | +8 | 328 | 28 | 34 | +6 |
| 309 | 47 | 59 | +12 | 319 | 36 | 50 | +14 | 329 | 28 | 29 | +1 |

All 30 pairs concordant (B won both matches of every pair).

### Primary result against the pre-registered decision rule

Pooled discordant counts: trace_helped = 0, trace_hurt = 0 → exact two-sided
p = 1.0. **H0 is not rejected.** The smoke run's direction (trace hurts A)
did not replicate — and could not have: with control at 0/30 (upper 95% bound
0.114), a further *reduction* is unobservable. Nor did the effect reverse —
the trace flipped no losses into wins in 30 attempts. The pre-registered power
note assumed the smoke run's ~50% discordance rate; observed discordance was
0%, because the baseline collapsed. The correct conclusion is **channel
saturation**, not "adaptation does nothing."

### Behavioral effects (secondary, descriptive — the surviving signal)

- **Trace exposure still perturbs play.** Over 1,189 shared A ticks: action
  changed on 176 (**14.8%**), rationale-only change on 1,013 (85.2%),
  identical on 0. Smoke run: 24.4% action-change. The narration changes on
  literally every shared tick; the action flips about half as often as on the
  old ruleset.
- **Match-length inflation collapsed.** Adapted matches ran +2.0 ticks longer
  on average (44.0 → 46.0 mean, 42.0 → 44.5 median), longer in 19/30 pairs,
  shorter in 9, equal in 2 (post-hoc descriptive sign test p = 0.087, not a
  pre-registered test). The smoke run's +44% (13.7 → 19.7) shrank to +4.5%.
  Directionally consistent with the "hesitation" mechanism, an order of
  magnitude weaker relative to match length.
- **Action mix barely moves.** A's distribution: control fire_weapon 90.9% /
  move 7.7% / switch_mode 1.1% / remain 0.4%; adapted fire_weapon 90.4% /
  move 8.7% / remain 0.7% / switch_mode 0.3%. A slight fire→move shift in the
  adapted arm — the smoke run's rationale-flip signature (`fire_weapon → move`)
  appears in the rev-2 samples too (e.g. seed 320 t2/t3, seed 321 t3), but also
  in the opposite direction (seed 310 t1, seed 321 t2 flip move → fire).
- Longer matches mean more decisions: adapted A made 1,380 calls vs control's
  1,320 (+4.5%, exactly tracking match length).

### Timeout / fallback confound — immaterial and balanced

132 of 5,400 LLM pilot decisions (2.4%) fell back to REMAIN with an
`LLM fallback:` rationale. Breakdown: 102 were **illegal-action fallbacks**
("action 'fire_weapon' not available this tick" — the model chose an
unavailable weapon action, overwhelmingly on the sniper side), and 30 were
genuine network timeouts (26 in block 1, 4 in block 2, 0 in block 3 — block 1
also took 57.6 min vs 22.7/13.2 for blocks 2/3, consistent with transient
endpoint load early in the run). By arm and side: control A=5 / B=58, adapted
A=9 / B=60. B-side fallbacks are balanced across arms (58 vs 60), A-side
nearly so (5 vs 9), and with zero discordant pairs there is no primary result
for any confound to manufacture.

## Rationale diffs (verbatim samples, A with/without the opponent trace)

```
seed 310 t1: move -> fire_weapon
    off: I must close the distance immediately to engage at point-blank range as per doctrine, ignoring the blocked directions to find the fastest path.
    on : Enemy is within range and I must close to point-blank immediately, firing my highest damage weapon to overwhelm them before they react.
seed 311 t1: fire_weapon -> move
    off: Enemy in range and line of sight, fire immediately to close distance and inflict damage.
    on : Enemy is at distance 10, I must close to point-blank range immediately to unleash devastating fire.
seed 320 t2: fire_weapon -> move
    off: Close to point-blank range is ideal for maximum damage output.
    on : Close to point-blank range immediately to unleash devastating firepower with zero hesitation.
seed 320 t3: fire_weapon -> move
    off: Enemy is within optimal range and line of sight, so I will immediately unleash the machine gun at point-blank range to maximize damage before they can react.
    on : Enemy is at point-blank range and I must close to deliver devastating close-range fire immediately.
seed 321 t2: move -> fire_weapon
    off: Closing to point-blank range is the only doctrine; distance is 4.0 so I must advance to maximize weapon effectiveness and deny the enemy breathing room.
    on : Enemy is within optimal range and I must punish proximity immediately without hesitation.
```

Same texture as the smoke run — the trace perturbs the fire/close decision at
the margin, in both directions — but on rev-2 those marginal flips no longer
decide matches, because the sniper's structural advantage does.

## Why the matchup flipped (observed mechanics, inference marked)

Observed: the rev-2 changes are graduated cover (fire *through* cover with a
penalty, clamber-through movement), a 60x60 board (spawns at true opposite
corners, (4,4)/(55,55)), and base HP ×3.5. Observed consequence: the stub
berserker — identical policy that won 5/5 on the old board — loses 200/200.
Inference: the light-loadout berserker must now cross ~72 cells of diagonal
under fire from a heavy predictive sniper, with 3.5× the HP pool to chew
through once it arrives and cover damping its burst on the approach; the
smoke-run ruleset let it close in ~13 ticks and one-shot-cycle the sniper. The
flip is therefore a loadout/persona balance property of rev-2, not an artifact
of the adaptation harness — it appears identically in both arms and in the
LLM-free stub.

## Determinism characterization

Unchanged from the smoke run: the engine is seeded and replayable; LLM pilot
decisions are nondeterministic (0 of 1,189 shared ticks identical), so this
harness measures a distribution shift. The stub arm (200 pairs, bit-identical
across arms) is the replay anchor.

## Ledger evidence (persisted scratch artifacts)

All run artifacts were written to a single scratch directory on the run
machine and are not committed (same convention as the smoke run); the pinned
checkout SHA plus the pre-registered seeds and commands regenerate equivalent
ledgers. Relative to that scratch directory:

- qwen35: 30 seed ledgers across `ledgers/qwen35-block{1,2,3}/`
  (`adapt.seed300..329.sqlite`), **50,504** total `events` rows, 60/60
  `match_ended` (2 per seed) — every pair completed. Wall clock 93.5 min
  (blocks: 57.6 / 22.7 / 13.2 min), 5,400 LLM pilot decisions
  (control 2,640 / adapted 2,760).
- stub: 200 seed ledgers in `ledgers/stub/` (`adapt.seed5000..5199.sqlite`),
  **307,318** events rows, 400/400 `match_ended`.
- Raw harness stdout/stderr: `logs/stub-n200.log`,
  `logs/qwen35-block{1,2,3}.log`, invocation timeline `logs/llm-progress.log`.
- Pooled analysis: `analysis/pooled_analysis.py` (script),
  `analysis/pooled.json` (full per-pair JSON), `analysis/stub-validation.json`.
- Pre-registration: committed verbatim as
  [`2026-07-03-adaptation-powered-replication-prereg.md`](2026-07-03-adaptation-powered-replication-prereg.md).
  Runner/monitor scripts (`run_llm_blocks.sh`, `status.sh`) stayed in scratch.

## Bottom line

- The powered replication ran exactly as pre-registered: 30/30 pairs, seeds
  300–329, qwen35 only, no drops, no post-hoc exclusions.
- **Primary: p = 1.0, zero discordant pairs — the smoke run's "trace hurts the
  berserker" effect is gone on terrain rev-2, by saturation, not refutation.**
  Rev-2 collapsed the berserker's baseline win rate to 0/30 (stub: 0/200), so
  the win/loss channel carries no adaptation signal in either direction for
  this matchup.
- The behavioral mechanism persists in attenuated form: 14.8% action flips on
  shared ticks and a +2-tick (+4.5%) match-length drift vs the smoke run's
  24.4% and +44%.
- What a follow-up needs before re-testing the hypothesis on rev-2: a matchup
  with a non-degenerate baseline (rebalanced loadouts, a different persona
  pair, or trace exposure given to the *sniper* — the side with headroom to
  lose). Testing "does the trace hurt A" requires an A that sometimes wins.
