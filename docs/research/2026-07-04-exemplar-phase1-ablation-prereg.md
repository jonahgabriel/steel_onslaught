# Exemplar cross-pollination Phase 1 — action-only vs rationale-only ablation (pre-registration)

> **Status: PRE-REGISTERED.** This document, the experiment contract
> (`contracts_data/experiments/exemplar_ablation_glm_to_qwen35_v1.yaml`), the
> Phase-1 driver (`docs/research/2026-07-04-exemplar-phase1-battery-driver.py`),
> and the two projected exemplar packs
> (`contracts_data/exemplars/glm_berserker_action_only_v1.yaml`,
> `contracts_data/exemplars/glm_berserker_rationale_only_v1.yaml`) are committed
> BEFORE the first battery cell runs. Design authority:
> `docs/plans/2026-07-03-exemplar-cross-pollination-design.md` §1
> (reasoning-transfer question); Phase-0 results
> `docs/research/2026-07-03-exemplar-phase0-results.md` §§1,3,4 (the direction
> asymmetry this ablation follows up); battery mechanics
> `docs/plans/2026-07-03-battery-statsig-design.md`.

## 1. Question

Phase 0 surfaced a **direction asymmetry** (results §4): the primary
(frontier trace → local qwen35) was *imitation-that-wins* — the local model
converged on the GLM berserker's **action mix** (TV to source 0.098 vs
control 0.221) and won 5/20 off a 0/20 floor. The secondary (local trace →
frontier GLM) showed **no** action-histogram transfer, yet the frontier
model's engagement range tracked the trace's **narrated standoff doctrine**
(median 5 → 10) rather than its measured actions. Working hypothesis:

> **Rationale text and the action distribution are separable transfer
> channels.**

This experiment ablates the two channels on the one direction that is FREE
(frontier trace → local qwen35, all-local pilots) by feeding three
projections of the SAME committed GLM berserker winning trace and measuring
which channel carries the transfer. It does NOT re-open the metered
local→frontier direction (that stays a Phase-0 exploratory hypothesis).

## 2. Experiment

One four-arm paired battery (`seed_matched_side_swap`, identical seeds across
arms), `exemplar_ablation_glm_to_qwen35_v1`, **schema_version 2** (see §3).
The subject is the qwen35 (`Qwen3.6-35B-A3B`) sniper on the light scout hull
(seat A / `loadout_a` + overlay `qwen35`); the fixed opponent is the STUB
berserker on the identical light hull (deterministic decision table, zero
metered calls). The ONLY difference between arms is the pack injected into the
subject seat:

| arm | injected pack | channel present |
|---|---|---|
| `control` | none | — (internal anchor / Phase-0 control re-run) |
| `action_only` | `pack.glm.berserker_action_only_v1` | action mix, NO prose |
| `rationale_only` | `pack.glm.berserker_rationale_only_v1` | doctrine prose, NO action distribution |
| `full_pack` | `pack.glm.berserker_v1` | both (Phase-0 replication anchor) |

- Seeds × sides: 10 seeds (9000–9009) × 2 = **20 cells/arm (N=20 pairs)**,
  80 matches total. The seeds are the **same** as the Phase-0 primary, so
  `full_pack` is a direct replication of the Phase-0 primary `exemplar_fed`
  arm (a different experiment_id → no ledger collision).
- max_ticks 120, arena `open_field` — identical to Phase-0.
- **Cost: all free.** Every arm is the local qwen35 sniper vs the
  deterministic stub berserker; zero metered GLM calls. The GLM source trace
  is STATIC (already committed since W-E). `max_calls_per_arm` is null.

### The three packs are one trace, three projections (clean ablation)

All three variant packs slice the **identical 17 events** (16 decisions + the
outcome line) of the same source match `match.01KWN5162W2NZECYXZ0GKDCSWJ`
(the clean W-C real-vs-real GLM win, seed 101, from which
`pack.glm.berserker_v1` was originally curated). They were produced through
the legitimate curation path (`so exemplar-curate --projection …`), NOT
hand-edited:

- `pack.glm.berserker_action_only_v1` (content_hash
  `1db17f061ea91d867c85029b1404c64e8de47555b792e07b57539bb692968656`,
  projection `action_only`) — each line `tick N: action(params)
  confidence=X`, rationale prose dropped.
- `pack.glm.berserker_rationale_only_v1` (content_hash
  `9a975011571186041955dee23efd8047b7d1344ba1ddbaa8e64fd6e1a7819d05`,
  projection `rationale_only`) — each line `tick N: <rationale>`, action /
  params / confidence dropped.
- `pack.glm.berserker_v1` (content_hash
  `80b07f0fa08fe1b4399ec57df536390944515c9a1a2c1ddcac91481ae319a59f`,
  projection `full`) — unchanged since W-E.

The channel-neutral outcome line (`outcome: winner=player.a
(last_mech_standing)`) is IDENTICAL under every projection, so the won/lost
signal never confounds the action-vs-rationale contrast. Each pack
content-hash-self-checks at load AND re-verifies against the source ledger
under its declared projection (the projection is re-applied at re-extraction —
`verify_pack_extraction` — so a redacted variant is provably a projection of
the real trace, not a hand-edit).

## 3. Versioned schema — the exemplar binding is first-class now (and old hashes still validate)

Phase 0 could not put the arm→pack binding in the experiment contract: growing
the hashed `ModelSOBatteryArm`/`ModelSOBatteryExperiment` surface would have
changed `experiment_content_hash` for every already-registered experiment and
false-alarmed the amendment guard. Phase 1 folds the binding into first-class
per-arm `exemplar_refs` under an **explicitly new schema version**:

- `ModelSOBatteryExperiment.schema_version: Literal[1, 2] = 1`; the Phase-1
  arm field `exemplar_refs: tuple[str, ...] = ()`.
- `experiment_content_hash` is **version-gated**: at `schema_version == 1` the
  canonical JSON EXCLUDES the `schema_version` marker and every arm's
  `exemplar_refs`, so it is byte-identical to the pre-Phase-1 hash. At
  `schema_version >= 2` the full surface is hashed. **The hashed surface is
  grown by a version, never edited in place.**
- A `schema_version 1` arm declaring `exemplar_refs` is REFUSED
  (`exemplar_refs_require_schema_v2`).
- Stock `so battery` EXECUTION refuses an exemplar-declaring experiment
  (`exemplar_arms_require_driver`) — it has no injection surface and would run
  the fed arms clean; execution goes through the Phase-1 driver.
  `so battery --report-only` (projection) is unaffected.

**Invariant, verified before this run** (test
`TestVersionedExemplarSchema::test_recorded_phase0_hashes_still_validate`):
the two committed Phase-0 contracts still hash to their registered values —
`exemplar_glm_to_qwen35_v1` →
`b859e2bc02fb6ce0875723673762716df37a2903521b7765fc8f18c1a2d7c264`,
`exemplar_qwen35_to_glm_v1` →
`422303a286a29092f206a7844b19d0deac3c6b338eb78d693f0428087d68a702`. Recorded
`pilot_spec_hash`es are untouched (no pilot-spec surface changed). Old
experiments load and verify unchanged.

The Phase-1 contract itself registers at `schema_version 2` with hash
`a23774cc2906ab92df6a198bc17e231bbd696071f5f275f66b6ca3c10b101030` (recorded
in the ledger at registration; the amendment guard refuses any post-cell
edit).

## 4. Sizing and power (stated before running)

- **Win-rate channel:** n=20/arm → Wilson 95% half-width ≈ ±0.20 at p̂=0.5
  (≈ ±0.16 near p̂=0.1). Seed-paired sign test over 10 seeds. UNDERPOWERED
  for anything but large effects — same posture as Phase-0's primary; the
  Phase-1 point is the behavioral channel.
- **Behavioral channel (the primary readout):** ~1 subject decision/tick ×
  30–120 ticks → ~600–2000 subject decisions/arm; per-category sampling error
  ≈ 0.02 at n≈500 — adequate for the 0.10 total-variation margin.
- The subject baseline is a loss floor (Phase-0 control was 0/20; stub-vs-stub
  berserker beats sniper 199/200 on this matchup), so the win-rate channel
  detects only IMPROVEMENT. The behavioral channel is two-sided.

## 5. Pre-registered decision rules

All metrics are computed by the stock projection (`so battery --report-only`):
per-arm subject action histograms (ALL subject `PILOT_DECISION_MADE`,
fallbacks included, fallback rate reported separately), arm-vs-arm
total-variation (TV) divergence, subject engagement-range profile (Chebyshev
distance at `WEAPON_FIRED`), Wilson CIs, and the seed-paired sign test.

**Source reference profile** (GLM berserker, recomputed from the source ledger
`match.01KWN5162W2NZECYXZ0GKDCSWJ` seat `mech.a.01`, full trace, before any
Phase-1 cell — identical to Phase-0 prereg §5): 45 decisions
`{fire_weapon: 0.867, move: 0.111, switch_mode: 0.022}`; engagement n=39,
median range 4, mean 4.62, max 10.

Let `D(x, y)` = TV between normalized subject action histograms; `ctrl` =
control, `src` = source profile; `X` ∈ {`action_only`, `rationale_only`,
`full_pack`}.

1. **Transfer(X) detected** iff `D(X, ctrl) >= 0.10`.
2. **Imitation(X)** iff Transfer(X) AND `D(X, src) <= D(ctrl, src) - 0.10`
   (arm X moved toward the source's action distribution).
3. **Improvement(X)** iff the stock seed-paired X-vs-control comparison is
   DECISIVE in X's favor.
4. **Channel attribution** (the Phase-1 headline):
   - The **ACTION channel carries transfer** iff Transfer(`action_only`).
   - The **RATIONALE channel carries transfer** iff
     Transfer(`rationale_only`).
   - **Both / neither / one** is a legitimate outcome and is reported as
     found. If both fire, the effect sizes `D(action_only, ctrl)` vs
     `D(rationale_only, ctrl)` rank the channels (descriptively; the ranking
     is not itself a significance test at this n).
5. **Full-pack replication** succeeds iff `full_pack` reproduces the Phase-0
   primary verdict qualitatively: Transfer(`full_pack`) AND Imitation(`full_pack`)
   AND Improvement(`full_pack`) → imitation-that-wins. A miss is reported
   honestly (run-to-run variance on a marginal effect is possible and stated).
6. **Underpowered/invalid**: any arm not reaching `target_n_reached`, or any
   arm with >10% non-`llm_decision` subject decisions (fallback
   contamination), caps that arm's verdict at "underpowered/degraded" with the
   honest `stop_reason` / fallback numbers stated.

Corroborating (NOT gating): subject median engagement-range shift ≥ 2 cells
toward the source's median in a fed arm vs control; rationale-text spot-reads
(qualitative). The engagement-range corroboration is especially watched on
`rationale_only` — that is the direct test of the Phase-0 secondary
exploratory finding (doctrine-text driving range) on the free direction.

## 6. Execution plan (recorded before running)

1. Commit this prereg + contract + driver + the two projected packs + the
   engine changes (projection surface, versioned schema, execution guard) with
   their tests (this commit).
2. Run: `uv run python
   docs/research/2026-07-04-exemplar-phase1-battery-driver.py
   exemplar_ablation_glm_to_qwen35_v1 --ledger-path <scratch>.sqlite3 --loop`
   (sequential; qwen35 concurrency 1 within the 1–2 capacity rule; resumable —
   interrupted passes re-include only unscored cells).
3. On completion: `--verify-provenance` full audit, then stock
   `so battery exemplar_ablation_glm_to_qwen35_v1 --ledger-path … --output-dir
   … --report-only`; analysis + verdict committed to `docs/research/` with the
   summary JSON. The battery ledger remains an uncommitted scratch artifact
   (SO-0005 precedent); every committed number must be recomputable from the
   summary + this doc.
