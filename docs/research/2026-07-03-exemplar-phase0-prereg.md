# Exemplar cross-pollination Phase 0 — paired-battery pre-registration

> **Status: PRE-REGISTERED.** This document, the two experiment contracts
> (`contracts_data/experiments/exemplar_glm_to_qwen35_v1.yaml`,
> `contracts_data/experiments/exemplar_qwen35_to_glm_v1.yaml`), the driver
> (`docs/research/2026-07-03-exemplar-battery-driver.py`), and the second
> exemplar pack (`contracts_data/exemplars/qwen35_sniper_v1.yaml`) are
> committed BEFORE the first battery cell runs. Design authority:
> `docs/plans/2026-07-03-exemplar-cross-pollination-design.md` §§6-7;
> battery mechanics per `docs/plans/2026-07-03-battery-statsig-design.md`.
> Dispatch decisions in force: Phase-0 is model-to-model ONLY; FIXED pack per
> battery (no per-match sampling); every exemplar-fed run records target AND
> source persona/model attribution; the model pair is GLM<->qwen35 (qwen27 is
> retired, superseding the design doc's qwen35<->qwen27 pairing).

## 1. Question

Does injecting another model's recorded winning decision trace (an exemplar
pack) into an LLM pilot's prompt change its future strategy — and if so, is
the change **imitation** (converging on the source's play pattern),
**improvement** (winning more while NOT converging on the source), or
**no detectable transfer**? Win rate alone cannot distinguish these
(design §6), so the primary readouts are two ledger-derived behavioral drift
metrics computed by the stock battery report projection, plus the win-rate
channel stated with its (honest, wide) CI.

## 2. Experiments

Both experiments are two-arm paired batteries (`seed_matched_side_swap`,
identical seeds across arms) where the ONLY difference between arms is the
exemplar pack injected into the subject seat's prompt. Both use the
subject-fed-its-conqueror's-playbook structure: the subject is given the
winning trace of exactly the configuration it is losing to.

| | PRIMARY `exemplar_glm_to_qwen35_v1` | SECONDARY `exemplar_qwen35_to_glm_v1` |
|---|---|---|
| Direction | frontier trace -> local model | local trace -> frontier model |
| Subject (target) | qwen35 (`Qwen3.6-35B-A3B`) sniper, light scout hull | GLM-5.2 berserker, light scout hull |
| Fixed opponent | stub berserker, light scout hull | stub sniper, heavy ironclad hull |
| Exemplar pack (arm `exemplar_fed`) | `pack.glm.berserker_v1`, content_hash `80b07f0fa08fe1b4399ec57df536390944515c9a1a2c1ddcac91481ae319a59f` | `pack.qwen35.sniper_v1`, content_hash `9c30d66e4ab3a4b8fcbc2a42408890ad2801c0a942a90451c0671f9560c3356c` |
| Source attribution recorded | source=llm/glm-5.2/berserker -> target persona sniper | source=llm/Qwen3.6-35B-A3B/sniper -> target persona berserker |
| Arm `control` | no packs | no packs |
| Seeds x sides | 10 x 2 = 20 cells/arm (N=20 pairs, 40 matches) | 4 x 2 = 8 cells/arm (N=8 pairs, 16 matches) |
| Cost | all free (local qwen35 + stub) | METERED (GLM both arms), `max_calls_per_arm: 1800` enforced |
| max_ticks / arena | 120 / open_field | 120 / open_field |

Context notes, disclosed up front:

- Both light loadouts carry IDENTICAL hardware (machine_gun +
  shrapnel_thrower on scout_mk1), so the primary subject can literally
  execute the exemplar's weapon actions — imitation is mechanically
  available, not just stylistically.
- Both baselines are expected subject-loss floors (stub-vs-stub: berserker
  beats sniper 199/200 light-vs-light; light berserker 0/200 vs heavy sniper;
  qwen35 sniper lost 3/3 live W-C matches vs GLM berserker). The win-rate
  channel therefore detects only IMPROVEMENT, not degradation. The behavioral
  channel is two-sided.
- `pack.glm.berserker_v1` was curated (by the W-E engine lane) from W-C match
  seed 101, a REAL-vs-REAL match (GLM berserker beat qwen35 sniper).
  `pack.qwen35.sniper_v1` was curated this session via `so exemplar-curate`
  from a fresh source mint (seed 4242, qwen35 sniper-heavy beat a STUB
  berserker-light at tick 31, 31/31 llm_decision, zero fallbacks). The
  opponent kinds differ between the two sources; disclosed.
- Seed choice for the source mint (4242) was a curation decision, not part of
  a battery; the mint match is not a battery cell.

## 3. Why the arm->pack binding is NOT in the experiment contract

Battery-arm exemplar refs were deliberately deferred by the exemplar engine
commit (484473c): growing the hashed `ModelSOBatteryArm` model would change
`experiment_content_hash` for every previously registered experiment and
false-alarm the W-D amendment guard. The binding for these two experiments is
therefore pre-registered in THREE mutually checking places, all committed
before the first cell:

1. the `EXEMPLAR_BINDINGS` table in the committed driver
   (`docs/research/2026-07-03-exemplar-battery-driver.py`) — the execution
   path refuses arms absent from the table;
2. this document (§2 table, pack ids + content hashes);
3. mechanically, per cell: MATCH_STARTED records the applied pack id +
   content hash + source pilot_kind/model_id/persona_id on the subject seat's
   resolved-pilot record (replay honesty, design §4.1), and the driver
   hard-audits each cell post-commit plus offers `--verify-provenance` for a
   full re-audit against the committed pack registry.

Consequence: these two experiment ids MUST NOT be executed through stock
`so battery` (it has no exemplar surface and would run `exemplar_fed` cells
clean). Stock `so battery --report-only` remains the projection path. All
stock honesty machinery still applies: registration guard (amendment after
recorded cells refused), deterministic cell ids, MATCH_SCORED-gated resume,
atomic per-cell transactions, shared stop rules.

## 4. Sizing and power, stated before running

- **Primary win-rate channel:** n=20/arm -> Wilson 95% half-width ≈ ±0.20 at
  p̂=0.5 (≈ ±0.16 near p̂=0.1). Seed-paired sign test over 10 seeds.
  UNDERPOWERED for anything but large effects; stated up front. This is
  accepted because the Phase-0 point is the behavioral channel.
- **Secondary win-rate channel:** n=8/arm -> half-width ≈ ±0.30. Severely
  underpowered; it exists to prove the metered direction runs end-to-end and
  to collect behavioral data. If GLM spend/reliability forces a stop, the
  honest `stop_reason` (`budget_exhausted`) is the result — never a silent
  shrink.
- **Behavioral channel:** at ~1 subject LLM decision/tick and 30-120 ticks
  per match, expect ~600-2000 subject decisions/arm (primary) and ~250-900
  (secondary). Per-category sampling error at n≈500 is ~0.02 — adequate for
  the 0.10 total-variation margin below.

## 5. Pre-registered decision rules

All metrics are computed by the stock projection
(`so battery --report-only`): per-arm subject action histograms (ALL subject
`PILOT_DECISION_MADE`, fallbacks included — fallback rates reported
separately), arm-vs-arm total-variation (TV) divergence, subject
engagement-range profile (Chebyshev distance at `WEAPON_FIRED`), Wilson CIs,
and the seed-paired sign test. Source-trace reference profiles (computed from
the surviving source ledgers with the projection's exact scan method, full
seat trace, before any battery cell ran):

- GLM berserker source (45 decisions): `{fire_weapon: 0.867, move: 0.111,
  switch_mode: 0.022}`; engagement n=39, median range 4, mean 4.62, max 10.
- qwen35 sniper source (31 decisions): `{fire_weapon: 0.484, vent: 0.484,
  remain: 0.032}`; engagement n=7, median range 1, mean 1.71, max 6.

Let `D(x,y)` = TV distance between normalized subject action histograms.
With `fed` = exemplar_fed arm, `ctrl` = control arm, `src` = source profile:

1. **Transfer detected** iff `D(fed, ctrl) >= 0.10`.
2. **Imitation** iff transfer detected AND `D(fed, src) <= D(ctrl, src) - 0.10`
   (the fed arm moved toward the source's distribution).
3. **Improvement** iff the stock seed-paired arm-vs-arm comparison is
   DECISIVE in the fed arm's favor AND rule 2 does NOT hold (won more without
   becoming the source).
4. **Imitation-that-wins** (both 2 and 3): reported as such — ambiguous per
   design §1, resolved only by later experiments.
5. **No detectable transfer** iff `D(fed, ctrl) < 0.10` AND the paired
   comparison is not decisive.
6. **Underpowered/invalid**: any arm not reaching `target_n_reached`, or any
   arm with >10% non-`llm_decision` subject decisions (fallback
   contamination), caps the verdict at "underpowered/degraded" for that
   experiment with the honest stop_reason/fallback numbers stated.

Corroborating (not gating) evidence: subject median engagement-range shift of
>= 2 cells toward the source's median in the fed arm vs control; rationale
text spot-reads (qualitative only).

## 6. Execution plan (recorded before running)

1. Commit this prereg + contracts + driver + pack (this commit).
2. Primary: `uv run python docs/research/2026-07-03-exemplar-battery-driver.py
   exemplar_glm_to_qwen35_v1 --ledger-path <scratch>/primary.sqlite3 --loop`
   (sequential; qwen35 concurrency 1 within the 1-2 capacity rule).
3. Secondary: same driver, `exemplar_qwen35_to_glm_v1`, its own ledger
   (GLM concurrency 1). May run concurrently with the primary (different
   endpoints).
4. On completion (or honest stop): `--verify-provenance` full audit, then
   stock `so battery <id> --ledger-path ... --output-dir ... --report-only`;
   analysis + verdict committed to `docs/research/` with the summary JSONs.
   Battery ledgers remain uncommitted scratch artifacts (SO-0005 precedent);
   all committed numbers must be recomputable from the summaries + this doc.
