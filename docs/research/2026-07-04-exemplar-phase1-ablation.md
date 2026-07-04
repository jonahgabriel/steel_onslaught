# Exemplar cross-pollination Phase 1 — action-only vs rationale-only ablation (results)

> Companion to the pre-registration
> (`docs/research/2026-07-04-exemplar-phase1-ablation-prereg.md`, committed with
> the experiment contract + driver + the two projected packs + the engine
> changes at `e01cbb0`, BEFORE any battery cell ran) and the exemplar design
> doc (`docs/plans/2026-07-03-exemplar-cross-pollination-design.md` §1). Official
> numbers are the stock projection (`so battery
> exemplar_ablation_glm_to_qwen35_v1 --report-only`); the committed summary is
> `2026-07-04-exemplar-phase1-ablation.summary.json`. The battery ledger is an
> uncommitted scratch artifact (SO-0005 precedent); every number here is
> recomputable from the committed summary + the packs + this doc.

## Headline (registered)

**The transfer rides the RATIONALE channel, not the action channel.** Feeding
the qwen35 sniper the GLM berserker's winning trace as **narrated doctrine
only** (rationale prose, no action distribution) moved its action histogram
decisively toward the source — TV(rationale_only, control) = **0.2299**,
TV(rationale_only, source) = **0.076** (converged toward the source by 0.21
past a 0.284 control baseline) → **transfer + imitation** under the
pre-registered rules. Feeding it the **action mix only** (action + confidence,
no prose) did **not** clear the gate — TV(action_only, control) = **0.0685**
(< 0.10) → **no detectable transfer**. The two arms slice the IDENTICAL 17
events of the same source trace; the only difference is which channel was
redacted. So on this substrate the doctrine *text* is the load-bearing
transfer channel and the raw action *distribution* is not.

This **confirms and extends the Phase-0 direction asymmetry** (results §3-4):
Phase 0 saw the *frontier* model track a local trace's narrated doctrine
rather than its actions; Phase 1 shows the *local* model does the same —
rationale text drives behavioral convergence more than the action mix does,
in the very direction (frontier→local) where Phase 0 had attributed the
transfer to "action-mix absorption." The Phase-0 primary read
(imitation-via-action-mix) is **superseded**: with the channels separated, the
prose carries it.

**The behavioral imitation did NOT convert to wins.** Every arm lost the
matchup (control 0/20, rationale_only 0/20, full_pack 1/20, action_only 2/20;
no paired comparison decisive). Unlike the Phase-0 primary
(imitation-*that-wins*, 5/20), Phase 1 is **imitation-without-winning**: the
sniper adopted the berserker's fire-heavy aggression but a light sniper hull
still cannot out-trade the stub berserker — consistent with the standing
"hull, not doctrine, is the dominant axis" finding
(`2026-07-03-persona-balance-rev2.md`). See §4 on the win-rate replication
miss.

## 1. Setup

Four-arm paired battery `exemplar_ablation_glm_to_qwen35_v1` (schema_version 2,
content hash `a23774cc2906ab92df6a198bc17e231bbd696071f5f275f66b6ca3c10b101030`,
registered in the ledger 2026-07-04T15:47:03Z, ~3.6 min AFTER the prereg commit
`e01cbb0` at 15:43:24Z). Subject = qwen35 (`Qwen3.6-35B-A3B`) sniper, light
scout hull; fixed opponent = stub berserker, identical hull. 10 seeds
(9000-9009) × 2 sides = 20 cells/arm, 80 matches, max_ticks 120, open_field.
All-local pilots: **zero metered GLM calls** (the GLM trace is static, curated
in W-E). All four arms reached `target_n_reached`.

The three fed arms inject three projections of the ONE source trace
(`match.01KWN5162W2NZECYXZ0GKDCSWJ`, the clean W-C GLM win, 16 decisions + the
outcome line — identical slice event_ids across all three), curated through
`so exemplar-curate --projection …` (never hand-edited; each pack
content-hash-self-checks and re-verifies against the source ledger under its
declared projection):

| arm | pack | content_hash | channel |
|---|---|---|---|
| control | none | — | — |
| action_only | pack.glm.berserker_action_only_v1 | `1db17f06…` | action mix, no prose |
| rationale_only | pack.glm.berserker_rationale_only_v1 | `9a975011…` | doctrine prose, no action distribution |
| full_pack | pack.glm.berserker_v1 | `80b07f0f…` | both (Phase-0 replication anchor) |

**Provenance: 80/80 cells verified** — every fed cell's MATCH_STARTED records
exactly its arm's contract-declared pack (id + content hash + source
glm-5.2/berserker) on the subject seat and nothing on the opponent seat;
`--verify-provenance` re-audits all 80 against the committed registry
(`provenance audit: 80/80`).

## 2. Behavioral channel (the pre-registered primary readout)

Subject action histograms (proportions; ALL subject `PILOT_DECISION_MADE`,
fallbacks included per prereg §5):

| action | source (GLM) | control | action_only | rationale_only | full_pack |
|---|---|---|---|---|---|
| fire_weapon | 0.867 | 0.641 | 0.657 | **0.823** | 0.777 |
| move | 0.111 | 0.053 | 0.105 | 0.102 | 0.101 |
| vent | — | 0.161 | 0.162 | 0.059 | 0.106 |
| remain | — | 0.122 | 0.073 | 0.017 | 0.016 |
| switch_mode | 0.022 | 0.022 | 0.003 | — | — |
| subject decisions | 45 | 638 | 647 | 581 | 546 |

Total-variation distances (source profile = GLM berserker, 45 decisions
`{fire 0.867, move 0.111, switch 0.022}`, recomputed from the source ledger;
prereg §5). Pre-registered margins: transfer at TV(X,ctrl) ≥ 0.10; imitation at
TV(X,src) ≤ TV(ctrl,src) − 0.10.

| arm X | TV(X, ctrl) | transfer? | TV(X, src) | TV(ctrl, src) | imitation? |
|---|---|---|---|---|---|
| action_only | **0.0685** | **NO** (< 0.10) | 0.2349 | 0.2837 | no |
| rationale_only | **0.2299** | **YES** | **0.0757** | 0.2837 | **YES** (moved 0.208 toward source) |
| full_pack | 0.1829 | YES | 0.1227 | 0.2837 | YES (moved 0.161) |

Inter-arm TV (stock projection): action_only↔rationale_only 0.1658;
action_only↔full_pack 0.1197; rationale_only↔full_pack **0.0477** (the full
pack sits almost on top of the rationale-only arm — both fire-heavy).

### Verdicts (pre-registered rules §5)

- **action_only → rule 5, NO DETECTABLE TRANSFER.** TV(X,ctrl)=0.0685 < 0.10
  and the paired comparison is not decisive (0-2-8, p=0.50). The action
  distribution alone did not move the subject.
- **rationale_only → transfer + imitation (rule 2), WITHOUT winning.**
  TV(X,ctrl)=0.2299 and TV(X,src)=0.0757 ≤ 0.2837−0.10; fire_weapon 0.823
  lands next to the source's 0.867. Win-rate did not improve (0/20; paired
  0-0-10 tie, p=1.0), so it is **not** rule-4 imitation-that-wins.
- **full_pack → transfer + imitation, WITHOUT winning** (rule 2, not 4).
  Replicates the Phase-0 primary's *behavioral* verdict (imitation) but not its
  *win-rate* gain (§4).

### Channel attribution (the Phase-1 headline, prereg §5.4)

The **rationale channel carries transfer** (rationale_only fires, decisively);
the **action channel does not** (action_only sub-threshold). Effect-size
ranking (descriptive): TV(rationale_only, ctrl) 0.230 ≫ TV(action_only, ctrl)
0.068. The narrated doctrine is ~3.4× the action-distribution channel by this
measure.

### Non-additivity (exploratory)

full_pack carries BOTH channels yet imitates the source LESS than rationale_only
alone: TV(full, src) 0.1227 vs TV(rationale_only, src) 0.0757; fire_weapon
0.777 (full) sits *below* 0.823 (rationale_only). Adding the structured
action-format scaffolding back **tempered** the prose-driven convergence rather
than reinforcing it — the channels are not additive on this substrate. Reported
as a hypothesis, not a registered claim (one matchup, one pack, N=20).

## 3. Win-rate channel (pre-registered as underpowered)

| arm | W-L-D | win rate | Wilson 95% CI | llm_calls |
|---|---|---|---|---|
| control | 0-20-0 | 0.000 | [0.000, 0.161] | 1276 |
| action_only | 2-18-0 | 0.100 | [0.028, 0.301] | 1294 |
| rationale_only | 0-20-0 | 0.000 | [0.000, 0.161] | 1162 |
| full_pack | 1-19-0 | 0.050 | [0.009, 0.236] | 1092 |

Seed-paired sign tests vs control (exact binomial): action_only 0-2-8
(p=0.50), rationale_only 0-0-10 (p=1.0), full_pack 0-1-9 (p=1.0) — **none
decisive**. No arm produced a significant win-rate gain; the behavioral
transfer did not convert to victories on this hull-dominated matchup.

## 4. Replication of the Phase-0 primary (full_pack anchor)

The full_pack arm re-ran the exact Phase-0 primary exemplar_fed configuration
(pack.glm.berserker_v1, same seeds 9000-9009). Split verdict:

- **Behavioral imitation REPLICATES.** full_pack converged toward the source
  (TV-to-src 0.123; imitation YES), reproducing Phase-0's imitation direction.
- **The marginal win-rate gain does NOT replicate.** Phase-0 primary reported
  full_pack 5/20 (paired 5-0-5, p=0.0625 — "directionally unanimous, marginally
  significant, at the floor of significance"). Here full_pack is 1/20 (paired
  0-1-9, p=1.0). The Phase-0 win effect sat exactly on the p=0.0625 boundary and
  was explicitly labelled non-definitive; this independent run at the same N
  does not reproduce it. Honest reading: the **behavioral** transfer is the
  robust, replicable Phase-0 result; the **win-rate** bump was a marginal
  effect that did not survive re-running. This is exactly why the Phase-0 doc
  refused to call it definitive.

## 5. Robustness — the fallback confound and the engagement metric

**Fallback asymmetry (disclosed).** Subject fallback rates: control 4.9%
(31/638), action_only 4.2% (27/647), rationale_only 1.0% (6/581), full_pack
1.5% (8/546) — all below the 10% invalidation rule, but NOT uniform. The cause
is run order, not arm: the battery runs all cells of one arm before the next
(control + action_only ran first, during a window with endpoint contention
from concurrent probes/warmup; rationale_only + full_pack ran later,
uncontended). Fallbacks are REMAIN, so the higher early-arm fallback inflates
control/action_only's `remain` share and could inflate TV(fed, ctrl).

**Robustness recompute (fallbacks excluded, `llm_decision` only) — every
verdict holds:** TV(action_only, ctrl) 0.0653 (still < 0.10, no transfer);
TV(rationale_only, ctrl) 0.2041, TV-to-src 0.0661 (still transfer + imitation);
TV(full_pack, ctrl) 0.1605, TV-to-src 0.1097 (still transfer + imitation);
TV(ctrl, src) 0.2482. The channel attribution is NOT an artifact of the
fallback asymmetry — rationale_only's fire_weapon 0.831 (llm_decision-only) vs
control's 0.674 is a 0.16 shift no ~4% fallback can explain.

**Engagement range is flat (opponent-controlled).** All arms fire at median
range 1 (means 1.24-1.49, n_fires 358-407) — the stub berserker charges to
point-blank regardless, so range is opponent-controlled on this matchup (the
Phase-0 primary carried the same caveat). The interesting range signal in
Phase 0 was the *secondary* (frontier) direction, which this experiment did not
re-open.

## 6. What this does and does NOT claim

- **Claims:** on the free frontier→local direction, at N=20/arm, rationale text
  is the transfer channel that clears the pre-registered gate and the action
  distribution alone is not; the effect is robust to excluding fallbacks; the
  behavioral transfer is imitation (convergence toward the source) without a
  win-rate gain on this hull-dominated matchup.
- **Does NOT claim:** that this generalizes past this one matchup / arena / pack
  (fixed opponent, one source trace, three projections of it); that the
  non-additivity (full < rationale) is significant (N=20, one pack); that
  rationale-driven imitation would win on a balanced matchup (untested — needs
  the W-R rebalance); or that the action channel NEVER transfers (it may on a
  matchup where the source's exact actions are more distinctive than "fire a
  lot"). Resolving those needs the design doc's follow-ups (balanced matchup,
  multiple source traces, powered N).

## 7. Engine + schema deliverables (this wave)

- **Projection channels** on exemplar packs (`ExemplarProjection`
  full/action_only/rationale_only): extraction re-applies the declared
  projection at `verify_pack_extraction`, so a redacted variant self-checks
  against its source ledger (proved not a hand-edit). FULL is byte-identical to
  the pre-Phase-1 extractor — every existing pack loads and hashes unchanged.
  `so exemplar-curate --projection`.
- **Versioned experiment schema** (`schema_version` 1|2 + first-class per-arm
  `exemplar_refs`): `experiment_content_hash` is version-gated so the recorded
  Phase-0 hashes (`b859e2bc…`, `422303a2…`) still validate byte-identically; v2
  hashes the full surface. The hashed surface is grown by a version, never
  edited in place. Stock `so battery` execution refuses an exemplar-declaring
  experiment (`exemplar_arms_require_driver`); execution rides the Phase-1
  driver, which reads the first-class refs (no side-table binding).
- **Pilot robustness fix** (surfaced by the rationale_only arm): an LLM MOVE
  with an out-of-vocab direction (qwen35 improvised a compass `'e'` when its
  exemplar carried only prose) now falls back gracefully to a labelled
  LLM_FALLBACK REMAIN instead of emitting an illegal MOVE_INTENT that
  hard-crashed the resolver (commit `f1efc55`). Every already-scored cell had
  scored without an illegal direction (else it would have crashed), so the fix
  is consistent with all 80 recorded cells.

## 8. Reproduction

- Pre-registration commit `e01cbb0` (contract + driver + both packs + prereg
  doc + engine, pushed before the first cell). Pilot fix `f1efc55`.
- Execution: `uv run python
  docs/research/2026-07-04-exemplar-phase1-battery-driver.py
  exemplar_ablation_glm_to_qwen35_v1 --ledger-path <scratch>.sqlite3 --loop`
  (sequential, qwen35 concurrency 1, resumable).
- Provenance: same driver `--verify-provenance` (80/80).
- Projection: `uv run so battery exemplar_ablation_glm_to_qwen35_v1
  --ledger-path <scratch>.sqlite3 --output-dir <dir> --report-only`; committed
  summary `2026-07-04-exemplar-phase1-ablation.summary.json`.
