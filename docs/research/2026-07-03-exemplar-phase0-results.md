# Exemplar cross-pollination Phase 0 — results

> Companion to the pre-registration
> (`docs/research/2026-07-03-exemplar-phase0-prereg.md`, committed with the
> experiment contracts + driver at `9cbb51b` BEFORE any battery cell ran) and
> the design note (`docs/plans/2026-07-03-exemplar-cross-pollination-design.md`
> §§6-7). Stock projections: `so battery --report-only`; summary JSONs
> committed alongside this doc. Battery ledgers are uncommitted scratch
> artifacts (SO-0005 precedent); every number here is recomputable from the
> committed summaries + the analysis method pinned in the prereg.

## Headline

**The primary experiment detected transfer, and its direction is
imitation-that-wins** (pre-registered rule 4): a qwen35 sniper fed the GLM-5.2
berserker's winning trace moved its action distribution TOWARD the source
(TV to source 0.098 vs the control's 0.221) AND started winning matches its
control self never won (5/20 vs 0/20; seed-paired 5-0-5 in the fed arm's
favor). Cross-model, cross-persona, frontier-to-local prompt-level transfer
is real on this substrate, and at this floor baseline it helped rather than
merely homogenized.

**The secondary (metered, local-trace-to-frontier) verdict is no detectable
transfer on the pre-registered gates** (TV between arms 0.032, win rate 0/8
in both arms) — with one loud exploratory anomaly: the GLM subject's fire
range shifted from median 5 to median 10 on identical seeds, matching the
source trace's narrated standoff doctrine rather than its measured actions
(§3).

## 1. Primary — `exemplar_glm_to_qwen35_v1` (frontier trace -> local model)

40/40 cells MATCH_SCORED, both arms `target_n_reached` (contract hash
`b859e2bc02fb6ce0875723673762716df37a2903521b7765fc8f18c1a2d7c264`,
registered in the shared ledger before the first cell; ~17 min wall on the
local qwen35 endpoint).

### Win-rate channel (pre-registered as underpowered; CI stated)

| arm | n | W-L-D | win rate | Wilson 95% CI |
|---|---|---|---|---|
| exemplar_fed | 20 | 5-15-0 | 0.250 | [0.112, 0.469] |
| control | 20 | 0-20-0 | 0.000 | [0.000, 0.161] |

Seed-paired (10 seeds, exact binomial sign test): **5 fed-better, 0
control-better, 5 ties**, p = 0.0625; the stock paired-CI decisiveness flag is
YES ([0.566, 1.000] excludes even odds). Honest reading: every seed that
separated the arms separated in the fed direction, but 10 paired seeds is the
floor of significance (p sits at the 0.0625 boundary) — the win-rate claim is
"consistent, directionally unanimous, marginally significant," not
definitive. The arm-level CIs barely separate (fed lower bound 0.112 vs
control upper bound 0.161).

### Behavioral-drift channel (the pre-registered primary readout)

Subject action histograms (proportions; fed n=613 decisions, control n=651,
source n=45 full trace):

| action | source (GLM berserker) | exemplar_fed | control |
|---|---|---|---|
| fire_weapon | 0.867 | 0.814 | 0.697 |
| move | 0.111 | 0.085 | 0.060 |
| switch_mode | 0.022 | 0.003 | 0.022 |
| vent | — | 0.093 | 0.137 |
| remain | — | 0.005 | 0.084 |

Total-variation distances (pre-registered margins: transfer at
D(fed,ctrl) >= 0.10; imitation at D(fed,src) <= D(ctrl,src) - 0.10):

- **D(fed, ctrl) = 0.1416** -> transfer DETECTED.
- **D(fed, src) = 0.0979 vs D(ctrl, src) = 0.2212** (moved toward the source
  by 0.123) -> IMITATION signal.
- Paired win-rate comparison decisive in the fed arm's favor -> improvement
  condition also met -> **rule 4: imitation-that-wins.**

The imitation is legible action-by-action: the fed sniper nearly stops
`remain`-ing (0.5% vs 8.4%) and vents less, converting that time into fire
and forward movement — the berserker source's profile. Because both light
loadouts carry identical weapons, the source's exact actions were executable,
and the fed arm used them.

Engagement-range profile (corroborating metric): no meaningful shift — fed
median 1 (mean 1.36, n=477 fires), control median 1 (mean 1.27, n=401). Both
below the pre-registered 2-cell margin. Context: the fixed stub berserker
charges to point-blank regardless, so range is opponent-controlled in this
matchup; the histogram, not range, carries the drift signal here.

Rationale texture (qualitative): early-tick control rationales hold position
("remaining in position maintains standoff", "avoid unprovoked engagement");
early-tick fed rationales advance ("advancing cautiously to acquire target",
"close the distance and gain sensor lock") — while still narrating in sniper
vocabulary ("maintaining maximum standoff range" WHILE closing). The exemplar
shifted behavior more than it shifted self-description; decision/rationale
divergence is a caveat for any future rationale-only analysis.

Validity: fallback contamination fed 0/613, control 1/651 (0.15%) — far
below the 10% invalidation rule. llm_calls: fed 1226 / control 1302 (counts
include the zero-cost stub opponent seat).

## 2. Provenance verification (replay honesty, design §4.1)

- Driver full audit: **40/40 primary + 16/16 secondary scored cells**
  verified — the subject seat records exactly the pre-registered pack (id +
  content hash + source attribution), all other seats record none, and every
  recorded pack re-verifies against the committed registry
  (`--verify-provenance`).
- Side-swap carriage spot-check (secondary, seed 9500): on side `a` the pack
  rides `mech.a.01`; on side `b` it rides `mech.b.01` — the exemplar travels
  WITH the subject configuration through the pairing swap, exactly like the
  overlay.
- Raw ledger spot-check (seed 9000, side a): the `exemplar_fed` cell's
  MATCH_STARTED subject record carries
  `pack.glm.berserker_v1` / `80b07f0f…319a59f` /
  `source llm/glm-5.2/berserker` on the sniper-target seat (dispatch decision
  (c): both target and source attribution readable from the ledger alone);
  the control cell carries `exemplar_packs: []`. First subject
  LLM_COMPLETION_REQUESTED rows: fed `exemplar_pack_ids=[pack.glm.berserker_v1]`,
  `system_prompt_sha256=3122a3cd…`; control `[]`, `6308c473…` — distinct wire
  prompts, pack provably carried (the engine's committed carriage tests pin
  the sha equals sha256(persona prompt + addendum)).

## 3. Secondary — `exemplar_qwen35_to_glm_v1` (local trace -> frontier model, METERED)

16/16 cells MATCH_SCORED, both arms `target_n_reached` (contract hash
`422303a286a29092f206a7844b19d0deac3c6b338eb78d693f0428087d68a702`; ~2h50m
wall). The enforced GLM budget never tripped: llm_calls 576/1800
(exemplar_fed) and 594/1800 (control), both seats counted — the metered GLM
subject seat accounts for ~288/297 requests per arm. ~30 GLM read-timeouts
across the battery became honestly-labelled `llm_fallback` REMAIN decisions:
subject fallback rate 12/288 = 4.2% (fed), 18/297 = 6.1% (control) — below
the 10% invalidation rule, so the battery is valid, with GLM flakiness noted.

### Win-rate channel

| arm | n | W-L-D | win rate | Wilson 95% CI |
|---|---|---|---|---|
| exemplar_fed | 8 | 0-8-0 | 0.000 | [0.000, 0.324] |
| control | 8 | 0-8-0 | 0.000 | [0.000, 0.324] |

Seed-paired: 0-0-4 (all ties), p = 1.0, not decisive. The sniper-heavy floor
did not move: the conqueror's playbook did not produce wins for GLM here.

### Behavioral-drift channel

Subject action histograms (fed n=288, control n=297, source n=31):

| action | source (qwen35 sniper) | exemplar_fed | control |
|---|---|---|---|
| fire_weapon | 0.484 | 0.823 | 0.795 |
| vent | 0.484 | 0.000 | 0.000 |
| move | — | 0.118 | 0.135 |
| remain | 0.032 | 0.045 | 0.061 |
| switch_mode | — | 0.014 | 0.010 |

- **D(fed, ctrl) = 0.0321** < 0.10 -> transfer NOT detected on the
  pre-registered gating metric.
- D(fed, src) = 0.4839, D(ctrl, src) = 0.4839 — no convergence toward the
  source's vent-heavy action mix (the GLM berserker never vents in either
  arm).
- **Verdict per the pre-registered rules: rule 5, no detectable transfer.**

### Exploratory finding (NOT a registered claim — reported for follow-up)

The corroborating engagement-range metric moved, a lot: fed subject fires at
median range 10 (mean 9.72, n=236) vs control median 5 (mean 6.44, n=235).
Per-cell paired medians (the honest unit, n=8 pairs on identical seeds):
five pairs shifted UP by +2 to +6 cells, three tied, zero shifted down
(exact sign test p = 0.0625 two-sided). Two things make this exploratory
rather than a registered result: (a) the registered transfer gate is the
action-histogram TV, which did not fire; (b) the pre-registered corroboration
direction was "toward the source's median" — and the source's MEASURED median
fire range is 1.0 (the sniper's fires happened after the stub berserker had
closed), so a shift to 10 is formally away from it. What the shift DOES match
is the source's narrated doctrine — the pack's rationale text repeats
"standoff", "maximum range", "punish overcommitment" in 14 of 16 lines. The
suggestive interpretation: the frontier model absorbed the trace's textual
intent rather than its recorded action surface — the reverse of the primary,
where the local model absorbed the action mix. A follow-up experiment (e.g.
action-only vs rationale-only pack ablation, per design §1's
reasoning-transfer question) is the right way to make this a claim; at n=8
pairs it is a hypothesis, not a finding.

## 4. Verdict and what it does NOT claim

- **Primary verdict: imitation-that-wins** (pre-registered rule 4).
  Transfer is real (TV 0.14 between arms fed identical seeds), its direction
  is convergence toward the exemplar source (0.098 vs 0.221), and it came
  with a directionally-unanimous, marginally-significant win-rate gain
  (5-0-5 paired, p=0.0625) off a 0/20 control floor.
- **Secondary verdict: no detectable transfer** per the pre-registered rules
  (gating TV 0.032 < 0.10; 0/8 both arms, all paired seeds tied). The
  engagement-range standoff shift (median 5 -> 10, five pairs up / zero down)
  is recorded as an exploratory hypothesis — doctrine-text transfer without
  action-mix transfer — not as a Phase-0 claim.
- Not claimed: that the imitation generalizes past this matchup (one fixed
  opponent, one arena, one pack per direction — fixed-pack per the dispatch
  decisions), that reasoning (vs surface action pattern) transferred (the
  rationale texture suggests style-injection more than strategy synthesis),
  or that the win-rate effect size survives a powered replication. Rule 4 is
  explicitly ambiguous between imitation-that-happens-to-work and genuine
  learning — resolving it needs the design doc's follow-ups (source-vs-source
  arms, exemplar-vs-exemplar, powered N).

## 5. Reproduction

- Pre-registration commit `9cbb51b` (contracts + pack + driver + prereg doc,
  pushed before the first cell). Engine surfaces: commit `484473c`.
- Execution: `uv run python docs/research/2026-07-03-exemplar-battery-driver.py
  <experiment_id> --ledger-path <scratch>.sqlite3 --loop` (qwen35 concurrency
  1, GLM concurrency 1; resumable — interrupted passes re-include only
  unscored cells).
- Projection: `uv run so battery <experiment_id> --ledger-path <scratch>.sqlite3
  --output-dir <dir> --report-only`; committed summaries:
  `2026-07-03-exemplar-glm-to-qwen35.summary.json`,
  `2026-07-03-exemplar-qwen35-to-glm.summary.json`.
- Drift-vs-source numbers: the scan method is the report projection's own
  (`projections/battery/report.py::_scan_cell` semantics), applied to the
  subject seat per arm and to the source seats named in the prereg §5.
