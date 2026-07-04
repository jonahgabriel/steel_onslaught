# W-R adaptation hypothesis re-test — PRE-REGISTRATION (SO-0010)

> Companion to `2026-07-04-wr-rebalance-batteries-prereg.md` /
> `-results.md`. This registers the re-test the W-R rebalance UNBLOCKED: the
> powered-adaptation hypothesis from
> `2026-07-03-adaptation-powered-replication.md` on a NON-DEGENERATE matchup.
> The stub validation below ran and is reported; the qwen35 LLM arm is
> dispatch-ready and DEFERRED (endpoint reasoning-model latency — see the
> results doc). This document is committed before the qwen35 arm runs.

## Why a re-test is now possible

The 2026-07-03 replication found the hypothesis **untestable on rev-2**: the
berserker-vs-sniper matchup was degenerate (A won 0/30 qwen35 pairs, 0/200
stub), so "does trace exposure reduce A's win rate" had no baseline to reduce.
Its bottom line: *a re-test needs a matchup with a non-degenerate baseline.*

The W-R rebalance produced exactly that. On the SAME matched-light
berserker-vs-sniper matchup, the new dials give **A a 0.485-0.533 win rate**
(persona battery `bers_vs_snip_light` 0.485 [0.417,0.554]; stub adaptation
control 0.533 [0.361,0.698]) — both sides win, so the win/loss channel finally
carries adaptation signal.

## Design (mirrors 2026-07-03-adaptation-powered-replication)

- **H1 (directional, from the smoke run):** opponent-trace exposure reduces the
  berserker's win rate vs control.
- **Matchup:** A = berserker (adapting pilot), B = sniper (observed opponent),
  BOTH matched light-scout hulls (`example_llm_berserker_light` /
  `example_llm_sniper_light`) — the newly non-degenerate arm.
- **Arms:** per seed, control (both blind) then adapted (same seed; A sees B's
  per-tick decision trace from the control match via `OpponentAwareClient`
  prompt injection; B unchanged).
- **N = 30 pairs (60 matches)**, seeds **6100-6129** (disjoint from the smoke
  200-209, replication 300-329, SO-0004 9101-9116, stub-validation 6000-6029).
- **Provider:** qwen35 only (`Qwen3.6-35B-A3B`, vLLM), concurrency 1,
  max_ticks 120. deepseek / qwen27 untouched.
- **Decision rule:** two-sided exact binomial sign test on pooled discordant
  pairs (`learning.stats.exact_binomial_sign_test`), reject H0 at p < 0.05;
  effect reversal or vanishing reported as headline. **Invalidation:** if the
  REMAIN-fallback rate exceeds 10% of A's decisions in either arm, the run is
  contaminated and re-run on a clear endpoint (the same rule the exemplar work
  used).

## Stub validation (ran 2026-07-04; pipeline + non-degeneracy check)

`so run-adaptation --provider stub --persona-a berserker --persona-b sniper
--n-matches 30 --seed 6000 --loadout-a example_llm_berserker_light
--loadout-b example_llm_sniper_light --max-ticks 120`:

```
A win-rate: control 16/30 = 0.533 [0.361, 0.698], adapted 16/30 = 0.533
paired (McNemar): trace-helped=0 trace-hurt=0 concordant=30 p=1.0000
rationale diffs: none (deterministic stub ignores the trace — by design)
```

This establishes, LLM-free, that (a) the harness runs on the new matchup and
(b) the matchup is non-degenerate (0.533 vs the rev-2 baseline's 0/30). The
stub cannot test H1 (it is deterministic and ignores the injected trace); it is
the replay anchor, exactly as in the prior replication.

## qwen35 arm — DISPATCH-READY, DEFERRED (honest)

Endpoint healthy (`/v1/models` → Qwen3.6-35B-A3B; direct chat completion ~1.9s)
but the current build emits chain-of-thought per call, so full pilot decisions
exceed the client per-call timeout (connectivity smoke: all calls timed out).
An N=30 run is timeout-prone and multi-hour — not completable in the W-R window
without a >10%-fallback-contaminated ledger (which the invalidation rule would
reject). Registered as the immediate next step for a session that first clears
the endpoint (disable the model's thinking mode or raise the client timeout),
then runs the command above with `--provider qwen35 --seed 6100`.
