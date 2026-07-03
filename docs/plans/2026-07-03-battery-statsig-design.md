# Battery runner + statistically-honest results (design note)

> **Status:** design note, not yet dispatched. Companion to
> `2026-07-03-exemplar-cross-pollination-design.md` (the measurement layer
> this doc's runner executes at scale), `2026-07-03-frontier-provider-matrix.md`
> (overlays that define this doc's experiment arms), and
> `2026-07-03-card-system-design.md` (deals-by-seat side-swap symmetry, the
> decisive-n variance tax this doc's sizing guidance must respect).
> **Operator brief (2026-07-03):** "I want to be able to run the system
> continuously so we can get statistically significant results."
> **Cross-ref:** `2026-07-03-mechanic-measurement-design.md` rides this
> doc's runner as its execution substrate — card ablations, mechanic
> design-intent verification, and the auto-balance loop are all this
> runner plus new metric/threshold wiring, not a second runner.

## 1. Thesis

"Continuously" does not mean a daemon. It means a **resumable battery**: a
fixed, pre-registered set of (arm, seed, side) match cells that gets worked
down over however many wall-clock sessions it takes, with no cell run twice
and no cell silently skipped.

The three primitives this rides, unchanged:

- An **experiment is a CONTRACT** (`contracts_data/experiments/*.yaml`,
  §2) — data, checked into git, fixed before the first match runs.
- **Matches are its executions** — each cell is one `MatchRunner` run,
  identical in every respect to `so run` except for how its `match_id` is
  derived (§3) and what gets recorded on `MATCH_STARTED` (§3).
- **Results are LEDGER PROJECTIONS** (§4) — pure compute over the recorded
  events, the same discipline `learning/stats.py` already applies to
  `so run-adaptation`'s output. No bespoke stats script with its own state.

**Why resumability, not a daemon, is the actual durability mechanism.**
This Mac's `launchd` bundles exist but do not fire reliably (memory
`feedback_local_durability.md`; `omni_home/CLAUDE.md`'s own Scheduled Ticks
section: "launchd bundle exists... but does not fire on this Mac"). A
battery that depends on an always-on process to make progress inherits that
unreliability. A battery whose progress is durably recorded in the
**ledger itself** does not: any restart — crash, reboot, operator Ctrl-C,
a `launchd` tick that silently didn't fire — resumes by reading what
already completed and running only what's outstanding. The completed set is
never a separate tracking file that can drift from what actually ran; it
*is* the ledger.

**A daemon/loop mode is sugar on top of a resumable runner, not a
prerequisite for one.** `so battery <experiment-id> --loop` is the same
outstanding-cell computation (§3) run in a sleep/repeat wrapper — useful for
`nohup so battery <experiment-id> --loop &` unattended overnight runs, but
the correctness property (never double-run, never lose progress) lives
entirely in the resumability, not in the loop. A single foreground
`so battery <experiment-id>` invocation that gets interrupted and re-run
manually five times over three days is exactly as statistically valid as
one `--loop` run left running — this is the point of building resumability
first.

## 2. Experiment contract

`contracts_data/experiments/*.yaml` — pure data, git-committed, the honesty
boundary described below.

Fields:

- `experiment_id` — stable id; the contract's filename stem.
- `arms` — list of `{ arm_id, loadout_a_ref, loadout_b_ref, overlay_refs:
  [...] }`. `overlay_refs` names overlay contracts per the frontier-matrix
  doc's mechanism (§2 there) — e.g. an arm pinning side A to
  `overlay.provider.gemini` and side B to `overlay.provider.qwen35`. **The
  overlay composition mechanism itself does not exist yet** — verified in
  that doc (§2: "grep -rin overlay... neither of which is a composition
  mechanism... So the overlay mechanism must be built") — so an arm's
  `overlay_refs` cannot resolve to anything runnable until that work lands
  (§7 sequencing).
- `seed_battery` — pre-registered: either an explicit seed list or a
  `{ seed_range_start, seed_range_count }` pair the runner expands
  deterministically. Either form is fixed in the contract, never generated
  at run time from a "master seed" the way `learn-experiment`'s
  `derive_experiment_seeds(experiment_seed, k)` derives per-trial seeds from
  a single seed at invocation (`llm/experiment.py`) — that pattern is fine
  for a tuner effectiveness sweep where K is a CLI flag chosen per
  invocation, but wrong here: this doc's honesty property requires the
  *exact* seed set to be readable from the committed contract file, not
  reconstructible only by re-running a derivation function with the right
  arguments.
- `pairing_rule` — same seeds across every arm (so arm-vs-arm comparisons
  are seed-matched) plus side-swap per seed, mirroring `DuelEvaluator`'s
  existing pattern (`learning/duel_evaluator.py`: "Per seed: two duels with
  sides swapped... Side-swapped pair (Decision #2)") and required by the
  card doc's "Explicitly designed-in constraints: Deals by SEAT (side-swap
  symmetry for the evaluator's paired batteries)" once card-system matches
  are in scope for a battery.
- `target_n` and/or a `stopping_rule` per arm — see §4 for what "decisive"
  means and how early-stop is reported honestly.
- `metrics` — which projections to compute (§4): win-rate CI at minimum,
  behavioral-drift metrics (exemplar doc §6) when the experiment concerns
  exemplar or cross-provider arms.

**Pre-registration is the honesty mechanism.** Arms, seeds, and the
stopping rule are fixed in the committed contract *before* the first match
in the battery runs — no peeking at partial results and quietly adding
seeds until the answer looks right (p-hacking by another name).
**Amending an experiment is a new contract id or revision, never an edit to
a contract with completed cells against it.** This is the same append-only
discipline the platform doctrine already states generally ("truth is
proven through contracts, event logs, materialized projections... A task is
not Done without durable evidence") applied specifically to the
pre-registration boundary: an experiment contract with any recorded match
against it is a fact of the past, not a draft.

**Naming collision to resolve at build time, flagged here rather than
silently inherited.** `llm/context_arms.py::ContextArm` already owns the
name "arm" for a different concept — the five prompt-context factors
`learn-experiment` sweeps (`llm_off`, `llm_replay_trace`,
`llm_decision_diff`, `llm_exemplar`, `llm_full_design_doc`). This doc's
"arm" is a full match configuration (loadout pair + provider overlay
refs) — a different axis entirely. The two can appear in the same
experiment vocabulary (a battery could, in principle, sweep both), so the
implementation should give this doc's concept its own type
(`ModelSOBatteryArm` or similar), not reuse or extend `ContextArm`.

## 3. Runner (`so battery <experiment-id>`)

**Cell identity is deterministic, not random.** `so run` mints
`match_id = f"match.{ulid.new().str}"` (`cli/main.py`) — fine for a one-off
match, wrong for a resumable battery, because nothing about a ulid says
which (arm, seed, side) cell it belongs to. `so battery` instead derives
`match_id = f"match.{experiment_id}.{arm_id}.{seed}.{side}"` — the cell's
identity *is* its match id. This is the one new mechanism this section
needs; everything else below is composition of what already exists.

**Execution reuses the `so run` wiring exactly**: `MatchRunner` +
`SQLiteLedger.append` subscribed before the fold (`cli/main.py`'s ordering
comment: "The ledger effect subscribes BEFORE the runner's fold so every
event lands in the append-only record in canonical order") + the scoring
reducer + `LeaderboardHandler`, all against **one shared ledger file for
the whole battery** — not one file per cell. `SQLiteLedger` already
supports this: `read_match_ids()` and `read_all_matches()`
(`ledger/sqlite_ledger.py`) both operate across every `match_id` in a
single file, which is exactly the multi-match-per-file shape a battery
needs and today goes unused for this purpose.

**`MATCH_STARTED` gains `experiment_id` + `arm_id` fields.** Verified
against the live payload, not assumed: today's `MATCH_STARTED`
(`match/runner.py::run()`) carries exactly `seed, max_ticks, mechs, arena`
— no experiment/arm/provider identity of any kind, confirmed independently
by the frontier-matrix doc's own audit of the same payload ("no pilot spec
id, no provider id, no content hash of anything"). That doc's §5/§7(a)
already commits to extending `MATCH_STARTED` with resolved overlay content
hashes as part of Wave 2's overlay-composition work. This doc's runner adds
`experiment_id`/`arm_id` to that same payload extension rather than
inventing a second one — one Wave-2-adjacent change to `MATCH_STARTED`'s
shape, not two uncoordinated ones. (Side is already recoverable without a
new field: mech ids are `mech.a.01`/`mech.b.01` by construction, and the
runner's own match_id already encodes it — see below — so `side` need not
be a payload field, only a match-id component.)

**Completion is tracked FROM THE LEDGER — no separate state file.** On
invocation, `so battery` computes the outstanding cell set:

```
outstanding = (all_arms × pre_registered_seeds × {side_a, side_b})
              − { cells whose deterministic match_id already has a
                  terminal MATCH_SCORED event in the shared ledger }
```

Reading `read_match_ids()` from the shared ledger and checking membership
by the deterministic match_id string is enough to know what ran — no
second JSON/SQLite tracking file that could drift from what the ledger
actually recorded. **Completion must be gated on `MATCH_SCORED`, not
`MATCH_STARTED`.** A crash or interruption mid-match leaves a `MATCH_STARTED`
row with no matching `MATCH_SCORED` for that match_id; if the outstanding
computation only checked for `MATCH_STARTED`'s presence, an interrupted
cell would be wrongly counted as done and silently dropped from the
battery. Checking for `MATCH_SCORED` specifically is what makes
interruption-safety actually hold, not just the deterministic match_id.

**`--loop` mode** repeats the outstanding-cell computation and runs
whatever remains, sleeping between passes, until every arm satisfies its
`target_n` or `stopping_rule` (§4) — the same computation as a single
invocation, just re-entered. Interruption-safe by construction, per the
above: SIGKILL at any point loses at most the one in-flight cell, which the
next invocation's outstanding-set computation naturally re-includes.

## 4. Stats projection

**Pure compute over ledgers, not a bespoke script.** `learning/stats.py`
already provides exactly the stdlib-only (no scipy/numpy, per its own
docstring) machinery this needs: `wilson_interval(successes, n, z=1.96)`
for a 95% CI on a win rate, and `paired_comparison(outcomes)` — currently
framed as candidate-vs-parent for the tuner gate and for
`run-adaptation`'s McNemar-style control-vs-adapted comparison
(`llm/adaptation.py`) — which generalizes directly to arm-vs-arm across a
battery's shared, pre-registered seed set, since every arm in an experiment
contract runs the *same* seeds (§2's pairing rule). No new statistical
machinery is proposed here; the new work is wiring battery results through
these existing pure functions and reporting the result honestly (below).

**Per-arm win rate** — `wilson_interval` over each arm's decisive
(non-draw) outcomes, same shape as `ModelSOPairedComparison` already
produces.

**Decisiveness** — a delta between two arms is DECISIVE when the
paired-difference CI excludes zero, the same framing `paired_comparison`
already applies (`effect_size`, `ci_low`/`ci_high`) generalized from
candidate-vs-parent to arm-A-vs-arm-B.

**Honest reporting of early stop.** Neither `ModelSOExperimentSummary`
(`llm/experiment.py`) nor `ModelSOPairedComparison`
(`learning/protocols.py`) has any concept of *why* a run has the n it has
— both assume the full K/seed count specified at invocation always
completes. A battery report needs a new field the existing types don't
have: `stop_reason: target_n_reached | stopping_rule_met | operator_abort`
per arm. An experiment that stops at n=40 of a pre-registered target_n=200
because the operator killed it must say so — silently reporting a CI as if
it were the pre-registered result is exactly the kind of self-report this
platform's doctrine exists to prevent (`omni_home/CLAUDE.md`: "Verify
actual state before reporting status").

**Behavioral-drift metrics alongside win rate**, per the exemplar doc's §6
— action-category distribution divergence and engagement-range profile —
computed from the same shared ledger, for the same reason that doc gives:
win rate cannot distinguish "got better" from "became the exemplar
source," and a battery running exemplar or frontier-vs-local arms needs
both signals, not win rate alone. Neither metric exists in code today; the
exemplar doc names them as new (§6 there: "new, because win rate cannot
distinguish...").

**Sizing guidance, stated so nobody expects significance from 20
matches.** `wilson_interval`'s margin term is
`z * sqrt(p(1-p)/n + z²/4n²) / (1 + z²/n)`, which at `p=0.5` and `n=200`
simplifies to roughly `1.96 * sqrt(0.25/200) ≈ 0.069` — a ±7-point half
width. That is the right order of magnitude to resolve a genuinely
decisive 10-point win-rate difference (e.g., 55/45): **~200 matches per
arm** is the floor this doc recommends for a headline win-rate claim.
Because the margin scales with `1/sqrt(n)`, halving the detectable effect
size requires roughly quadrupling n — a 5-point difference needs on the
order of 800 matches per arm, not 400. A 20-match battery has a Wilson
half-width around ±20 points at p=0.5 (`1.96 * sqrt(0.25/20) ≈ 0.219`) —
wide enough that almost nothing short of a near-total blowout would read
as decisive. State the target_n and the resulting CI width together in
every report; do not report a win-rate delta without them.

**Variance tax compounds, per the card doc.** The card system's Phase 2
already documents a decisive-n tax from card-luck ("Honest costs," "Balance
caution" in the card doc). An experiment whose arms run card-system matches
must size `target_n` from the compounded variance (card-luck × whatever
axis the battery is testing), not from a pre-card baseline — the exemplar
doc makes the identical point for exemplar × card-variance experiments
(§6 there, "Variance tax").

## 5. Capacity policy for LLM arms

**Stub/heuristic arms run in seconds — no gate.** A battery arm using
`stub` or the deterministic heuristic pilots imposes no load on shared
infrastructure; run these as fast as the local machine allows.

**LLM arms hit shared inference infra and need a policy, not just a
knob.** The deepseek provider (`providers.yaml`: `deepseek` →
`http://<tailscale-host>:8101/...`, the ".200" ds4 box per memory
`project_ds4_flash_200_migration.md`) is **single-slot FIFO** — one
in-flight request at a time on that host. A continuous, unattended battery
hammering it starves every other consumer of that box for the battery's
entire run. Policy for any arm resolving to a shared-infra provider:

- **Concurrency 1, configurable inter-match delay.** Never fire the next
  cell's LLM calls until the previous cell's match (and any other declared
  consumer's window) has cleared.
- **Off-peak preference.** No enforcement mechanism is proposed here — this
  is an operator-scheduling concern (`--loop` combined with a time-window
  check, or simply starting the loop overnight), not something the runner
  can infer from infra state it doesn't have visibility into.
- **Per-experiment call budget.** `learn-experiment` already has the right
  shape for this (`--budget` / `max_evaluations`, `cli/experiment.py`) —
  a battery needs the equivalent: a `max_calls_per_arm` (or per-experiment)
  ceiling in the contract, enforced by the runner refusing to start a new
  cell once the budget is spent, reported (not silently truncated) in the
  battery report's `stop_reason`.

**Current deepseek latency evidence, and what changes it.** `providers.yaml`'s
own evidence comments (landed in `5fdbced`, `a2911ff`) document deepseek-v4
decisions taking 24–107s wall time depending on reasoning length, with
`thinking:false`, `enable_thinking:false`, and **`reasoning_effort:low`**
all silently ignored on this serving stack — the 120s timeout / 2048
max_tokens cap currently in the contract is a bounded-ceiling mitigation,
not a latency fix. **Wave 2 (task list item 4, still pending as of this
note) is scoped to try `reasoning_effort:none`** — a distinct literal value
from the `low` already probed and found to be ignored; it is
undetermined, not assumed, whether `none` behaves differently on this
stack. Capacity policy here must assume the current 24–107s per-decision
range until that lands and is evidenced with its own probe, matching the
existing precedent (`providers.yaml`'s own comment block is the model for
what evidence a `reasoning_effort:none` probe should capture before
anyone trusts a new number). If it does collapse latency, the
single-slot/inter-match-delay policy above loosens accordingly — that is a
policy parameter change, not a design change.

**qwen35/qwen27 tolerate more concurrency.** Both live on a separate lab
host (`<tailscale-host>:8000`/`:8001`, `providers.yaml`) from deepseek's
`.200` box, served via vLLM rather than the single-slot stack — a battery
arm resolving to either can run with a looser concurrency policy than the
deepseek default above, though still bounded (this doc does not propose
unbounded concurrency against any shared host).

## 6. UI later, files first

Battery results render as a **markdown/JSON report first** — mirroring
`learn-experiment`'s existing precedent exactly (`_format_table` to stdout,
`summary.yaml` + `rows.yaml` to `--output-dir`, `cli/experiment.py`). A
`so battery` invocation should produce the equivalent: a plain-text arm
comparison table plus a machine-readable summary (win-rate CIs,
decisiveness, stop_reason, behavioral-drift metrics per §4) written to
disk.

**A deck stats panel is a follow-on projection, not part of this build.**
The leaderboard wiring landing in the in-flight Wave 1 work (task list
item 3 — `LeaderboardHandler` materializing `leaderboard_entries` into the
same SQLite ledger file, already wired in `so run`/`cli/main.py`) is the
reusable seam: a battery-results panel would be the same
projection-materialized-into-SQLite pattern, reading the shared experiment
ledger the same way the leaderboard reads a match ledger today. No UI work
is in scope for the initial build described here.

## 7. Sequencing

**Build after Wave 2.** Wave 2 (task list item 4: overlay composition +
`MATCH_STARTED` resolved-hash recording + Gemini/OpenRouter provider
entries) is what makes an experiment contract's `overlay_refs` (§2)
resolve to anything runnable, and this doc's `MATCH_STARTED` extension
(§3) rides the same payload-shape change Wave 2 already commits to making.
Dispatching this battery/statsig work before Wave 2 lands means building
against an `overlay_refs` field with nothing to compose.

**Prerequisite for the exemplar Phase-0 measurement.** Wave 3 (task list
item 5: frontier→local exemplar Phase-0 probe) is exactly the kind of
paired battery this doc's runner is built to execute continuously and
report on honestly — the exemplar doc's own §6 measurement section already
presumes a battery runner at scale; this doc is that runner (cross-ref
added there, see below).

**What exists today, verified by reading the source — not assumed:**

| Piece | Status |
|---|---|
| `so learn-experiment` (tuner effectiveness harness, `cli/experiment.py`) | EXISTS. Different axis (LLM-proposed candidate params vs a fixed match config); K trials × 5 `ContextArm`s + baseline, always runs the full fresh matrix into `--output-dir`. **Not resumable** — no ledger-checkpoint concept, reruns everything on every invocation. |
| `so run-adaptation` (paired control/adapted battery, `cli/adaptation.py`) | EXISTS. Same-seed pairing, McNemar-framed via `paired_comparison`, Wilson CIs via `wilson_interval`. **Not resumable** — `--ledger-dir` defaults to a fresh `tempfile.mkdtemp()` per invocation; nothing tracks what a prior invocation already ran. |
| `learning/stats.py` (`wilson_interval`, `exact_binomial_sign_test`, `paired_comparison`) | EXISTS, stdlib-only, reused as-is by §4 — no new statistics proposed. |
| `DuelEvaluator` side-swap-per-seed pairing (`learning/duel_evaluator.py`) | EXISTS, precedent for §2's pairing rule. |
| `SQLiteLedger.read_match_ids()` / `read_all_matches()` (multi-match-per-file) | EXISTS, unused today for cross-match battery bookkeeping — the substrate §3's resumability rides. |
| `contracts_data/experiments/*.yaml`, deterministic cell-keyed `match_id`, `MATCH_STARTED` `experiment_id`/`arm_id` fields, `stop_reason` reporting, `so battery` command, overlay mechanism itself | **DO NOT EXIST.** All new work, scoped above. |
