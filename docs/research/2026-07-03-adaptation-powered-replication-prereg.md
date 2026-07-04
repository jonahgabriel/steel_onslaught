# Pre-registration — powered adaptation replication on terrain rev-2

> **Provenance:** reproduced VERBATIM from the scratch-directory
> pre-registration file, written 2026-07-03T23:08Z — before any LLM-arm match
> ran. Companion report:
> [`2026-07-03-adaptation-powered-replication.md`](2026-07-03-adaptation-powered-replication.md).
> The `/tmp/so-adapt/` paths below are the run machine's scratch directory,
> preserved as written for pre-registration integrity; the scratch artifacts
> themselves are not committed.

Written 2026-07-03, BEFORE any LLM-arm match was run. Scratch checkout pinned at
`105980093b3a2878c82a3d8f6ff523d25803b318` (detached worktree at `/tmp/so-adapt/rt`;
HEAD = "evidence(SO-0004): W-B terrain rev-2 independent verification").

## Framing

This is a **replication on a new ruleset**, not a pooled extension of the
2026-07-03 smoke run (`docs/research/2026-07-03-adaptation-smoke-run.md`). The
game rules changed between the smoke run and this study (terrain rev 2:
obstacles are graduated COVER instead of walls, board 40x40 → 60x60, base HP
×3.5, natural stub match length 31–46 ticks / median 36 per SO-0004). Smoke-run
data and this study's data MUST NOT be pooled into one test.

## Hypothesis (directional, taken from the smoke run)

- **H1:** opponent-trace exposure REDUCES the berserker's (side A) win rate vs
  control on the terrain rev-2 ruleset — i.e. among discordant pairs,
  `trace_hurt > trace_helped`.
- **H0:** no paired shift (`P(trace_hurt) = P(trace_helped) = 0.5` among
  discordant pairs).

## Arms

Per the shipped harness `so run-adaptation` (`steel_onslaught/llm/adaptation.py`),
one **pair** per seed:

- **control** — A (persona `berserker`) vs B (persona `sniper`), both blind.
- **adapted** — same seed; A additionally sees B's per-tick decision trace from
  the control match (`OpponentAwareClient` prompt injection); B unchanged.

Loadouts: harness CLI defaults, same as the smoke run —
A = `contracts_data/loadouts/example_aggressive_light.yaml`,
B = `contracts_data/loadouts/example_predictive_heavy.yaml`.

## Provider / capacity

- LLM arm provider: **qwen35 ONLY** (endpoint from the gitignored local
  overlay; verified healthy via `/v1/models` before this pre-registration:
  model `Qwen3.6-35B-A3B`, vLLM). Concurrency 1 — the harness runs matches
  strictly sequentially and only one harness invocation runs at a time.
- deepseek (:8101) and qwen27 are OFF-LIMITS and will not be touched.
- Stub arms are free and used only for pipeline validation.

## Sample size, seeds, invocation blocks

- **N = 30 pairs (60 LLM matches)**, seeds **300–329** (disjoint from the smoke
  run's 200–209 and from SO-0004's 9101–9116).
- Run as **3 sequential invocations of 10 pairs** with disjoint pre-registered
  seed blocks (resilience against mid-run loss; the harness itself has no N
  cap):
  - block 1: `--seed 300 --n-matches 10` (seeds 300–309)
  - block 2: `--seed 310 --n-matches 10` (seeds 310–319)
  - block 3: `--seed 320 --n-matches 10` (seeds 320–329)
- All 30 pairs are analyzed. No block, pair, or seed may be dropped
  post hoc for any reason other than a hard harness crash, which will be
  reported verbatim if it happens.

## max_ticks = 120 (pre-registered deviation from the smoke run's 30)

The smoke run capped at 30 ticks on the OLD ruleset (natural length ~13 ticks).
On terrain rev-2 the natural stub match length is 31–46 ticks (median 36,
SO-0004), and the smoke run's observed mechanism (hesitation → longer matches)
means a tight cap would convert exactly the phenomenon under study into
truncation draws. `--max-ticks 120` matches the SO-0004 independently verified
rev-2 battery config; draws at 120 are then behavioral (A stopped closing), not
artifacts of an old-ruleset cap.

## Stub validation pass (pipeline check only — not hypothesis-bearing)

Before the LLM arm: `--provider stub --n-matches 200 --seed 5000` (seeds
5000–5199), max_ticks 120. Purpose: prove the report pipeline (pairing,
McNemar, Wilson, ledger persistence) end-to-end at scale on the new ruleset.
The stub is deterministic; expected trace-helped = trace-hurt = 0.

## Analysis plan / decision rule

Primary (pre-registered):
- Pool the 30 per-pair outcomes across the 3 blocks. Pooling rule: the paired
  sign test counts only discordant pairs, so pooled
  `trace_helped = Σ blocks`, `trace_hurt = Σ blocks`, fed to the repo's own
  `steel_onslaught.learning.stats.exact_binomial_sign_test` (two-sided exact
  binomial) — identical math to the harness's per-invocation McNemar report.
- **Decision rule: reject H0 at two-sided exact p < 0.05.** Direction read from
  the sign of `trace_hurt − trace_helped`. The exact p is reported regardless
  of outcome. If the effect reverses (trace HELPS) or vanishes on the new
  ruleset, that is reported as the headline finding.

Secondary (descriptive, all recomputed from the persisted sqlite ledgers):
- Per-arm A win-rate over all 30 pairs with 95% Wilson CIs
  (`steel_onslaught.learning.stats.wilson_interval`), draw counts.
- Match-length delta (mean/median ticks per arm).
- A's action-category distribution per arm (counts of move / fire_weapon /
  remain / etc. over all `PILOT_DECISION_MADE` events for `mech.a.01`).
- Shared-tick behavioral divergence: fraction of ticks where A's action
  changed vs rationale-only change (smoke-run metric).
- LLM fallback counts per arm/side (rationale prefix `LLM fallback:`) —
  timeout-confound check, mirroring the smoke run.
- Verbatim rationale-diff samples from the harness report.

Power note: at the smoke run's observed discordance (~50% of pairs discordant,
unanimous direction), N=30 → ~15 discordant, unanimous → p ≈ 6.1e-5. The
minimum unanimous discordant count clearing α=0.05 two-sided is 6 (p=0.03125).

## Artifacts (all under /tmp/so-adapt/, none committed by this session)

- `prereg.md` (this file), `logs/` (raw harness stdout/stderr per invocation),
- `ledgers/stub/`, `ledgers/qwen35-block{1,2,3}/` (per-seed sqlite ledgers),
- `analysis/` (pooled-stats script + JSON output),
- `2026-07-03-adaptation-powered-replication.md` (report, NOT YET COMMITTED).
