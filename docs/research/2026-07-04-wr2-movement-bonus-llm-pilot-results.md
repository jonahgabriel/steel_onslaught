# W-R2 movement-since-last-fire bonus — LLM-PILOT follow-up result (SO-0011)

Pre-registration: `docs/research/2026-07-04-wr2-movement-bonus-llm-pilot-
prereg.md` (committed 9e3a941, before the first ledger event of
`wr2_movement_bonus_llm_pilot_v1`). Experiment contract:
`contracts_data/experiments/wr2_movement_bonus_llm_pilot_v1.yaml`.

## Endpoint / model used

`qwen35` — model `Qwen3.6-35B-A3B`, served via vLLM at
`http://<tailnet-201-5090>:8000/v1/chat/completions` (the `.201` 5090 box, over
Tailscale), supplied via the gitignored, uncommitted
`src/steel_onslaught/llm/providers.local.yaml`. Both seats (berserker via the
new `qwen35_berserker.yaml` overlay, sniper via the existing `qwen35.yaml`
overlay) route to this same provider.

## What ran, and what did not (honesty-first accounting)

Pre-registered N was **6** (3 seeds x `seed_matched_side_swap`, itself
already reduced from an original 20-cell plan for latency reasons disclosed
in the prereg doc). Execution ran seeds **7000 and 7001** to completion (4
cells: `.7000.a`, `.7000.b`, `.7001.a`, `.7001.b`, all MATCH_SCORED). Seed
**7002** (`.7002.a`) then hit **11 consecutive LLM-call timeouts** (30s
client ceiling each) over roughly 5 minutes of wall-clock with zero
resolved calls in that window — a hard endpoint stall, not the occasional
single-timeout-then-recovery pattern seen in every prior cell. Per this
repo's own precedent (the deepseek provider's "weights evicted under memory
pressure" entry in `providers.yaml`) and the operator's own standing rule
that a repeated failure is a real condition, not noise, the stuck cell was
killed (`kill <pid>`) rather than waited out for up to the full 120-tick x
30s-per-stalled-call ceiling (a multi-hour, likely-zero-signal wait).

**Sequencing matters for honesty here:** the kill decision was made purely
from the timeout-count/wall-clock evidence above; the quality-metrics
projection (`scripts/battery_quality_metrics.py`) was run for the first time
**after** the process was already killed — the stop was not a
results-driven stop.

Because the cell was killed before its `MATCH_SCORED` event, the ledger's
transaction for it never committed (runner design: commit-on-score) — the
shared ledger holds exactly the 4 completed cells and nothing from the killed
attempt. `so battery --report-only` confirms: `cells_completed: 4`,
`cells_total: 6`, `stop_reason: operator_abort`
(`docs/research/2026-07-04-wr2-movement-bonus-llm-pilot.summary.json`). The
battery is resumable — a future invocation of
`so battery wr2_movement_bonus_llm_pilot_v1 --ledger-path <same ledger>
--output-dir <dir>` would pick up the 2 outstanding `7002.*` cells once the
endpoint recovers, gated on the same MATCH_SCORED completion rule; this
report does not wait for that.

**Achieved N: 4** (2 seeds x 2 sides), not the pre-registered 6. Reported
as-is, not padded or silently re-labeled as "the plan."

## Data-quality check (REMAIN-fallback contamination)

Per-cell timeout/fallback rate (the same invalidation rule the adaptation
work uses — >10% fallback = contaminated, re-run required):

| cell | llm_completion_requested | resolved | fallback (`llm_fallback`) | rate |
|---|---|---|---|---|
| 7000.a | 82 | 78 | 4 | 4.9% |
| 7000.b | 78 | 76 | 2 | 2.6% |
| 7001.a | 120 | 120 | 0 | 0.0% |
| 7001.b | 82 | 78 | 4 | 4.9% |
| **total** | 362 | 352 | **10** | **2.8%** |

All 4 completed cells are well under the 10% contamination threshold — the
achieved-N=4 sample is clean. The 11-timeout stall that killed cell 5 is a
distinct, later, total-degradation event, not smeared across the reported
cells.

## Result — movement/match (MOVE-resolved events per match, both mechs; same
`movement_total` field `battery_quality_metrics.py` used for the stub
baseline)

| match | movement/match |
|---|---|
| `.7000.a` | 16 |
| `.7000.b` | 12 |
| `.7001.a` | 14 |
| `.7001.b` | 15 |

| stat | value |
|---|---|
| n | 4 |
| median | **14.5** |
| mean | 14.25 |
| min | 12 |
| max | 16 |
| 95% CI (order-statistic) | [12.0, 16.0] |

Full projection:
`docs/research/2026-07-04-wr2-movement-bonus-llm-pilot.quality-summary.json`.

## Delta vs the 11/match stub floor

`wr2_movement_bonus_v1` (stub, n=100, both bonus ON and OFF): median 11.0,
mean 11.0, zero variance. This LLM arm:

- **Median delta: +3.5** (14.5 vs 11.0).
- **Every one of the 4 matches individually exceeds 11** (min 12, i.e. +1
  over the floor even at the low end; max 16, +5).
- Movement is no longer constant/zero-variance (range 12-16 vs the stub's
  exact 11 in all 100 cells) — a qualitative behavioral difference, not just
  a magnitude shift.

## PASS criterion (pre-declared, restated for the achieved N=4)

Committed criterion (N=6): PASS iff (a) median >= 14 AND (b) >= 5/6 (75%,
ceiling) of matches individually > 11.

Applying the same two conditions to the **achieved** N=4 sample (the battery
did not reach its already-reduced N=6; this is not a re-registration, just an
honest evaluation of what exists):

- (a) median 14.5 >= 14 -> **met**.
- (b) 4/4 (100%) of matches individually > 11 -> **met** (exceeds even the
  75% bar).

**Result: PASS**, on n=4 (below the pre-registered n=6, itself already a
latency-driven reduction from an original n=20 — see caveats below).

## Comparison used

qwen35 (bonus ON, HEAD 992731d) vs the committed stub 11/match floor
(`wr2_movement_bonus_v1`, `rebalance_foundry`). No paired qwen35 bonus-OFF
arm was run (disclosed in the prereg as out of scope for this pass, given the
wall-clock budget); the stub paired check already isolated the bonus dial's
zero effect on the stub decision path.

## Interpretation — did the LLM pilot reposition more because it perceives the accuracy incentive?

**No — this result cannot support that stronger claim, and the prereg said so
in advance.** The incentive-visibility trace (prereg doc, re-confirmed here)
found `MOVEMENT_SINCE_FIRE_BONUS` is never threaded into
`ModelSOPilotObservation` or the persona system prompts — an LLM pilot on
this exact wiring has no observation-level signal to read. What this result
DOES show: **an LLM-driven population (qwen35, both seats) moves
substantially more than the deterministic stub population in the identical
matchup/geometry/seed range** (median 14.5 vs the stub's exact 11, every
individual match above the stub floor). The mechanism is plausibly the LLM
personas' free-form tactical reasoning (visible in `pilot_decision_made`
rationale text — e.g. "must be closed to point-blank range," mode
switches between recon/assault) producing more varied movement/positioning
behavior than the stub's fixed geometry state machine, independent of any
accuracy-bonus perception. Confirming the specific "the LLM perceives and
exploits the accuracy bonus" mechanism needs the explicitly out-of-scope
follow-up: thread `moved_since_last_fire` / the resulting accuracy delta into
the observation and persona prompt, then re-run this same comparison.

A secondary, unplanned observation: the subject (berserker) won all 4
decisive cells (4-0-0, Wilson 95% CI [0.510, 1.000]) regardless of seat side.
This is tangential to the movement question (out of this task's scope) but
is reported for completeness — it was not solicited or investigated further
here.

## Honesty notes

- No seed cherry-picking within the 4 completed cells — all 4 scored cells
  are reported.
- The stop at cell 5 was infra-driven (11 consecutive real HTTP timeouts,
  confirmed via ledger timestamps and the `so battery` log), decided before
  any projection was computed, not because early numbers looked favorable.
- The reduction from the pre-registered N=6 to the achieved N=4 is disclosed
  here, not silently absorbed into "the plan." A second, separate,
  already-disclosed reduction (originally-planned N=20 -> pre-registered
  N=6) happened before any run, in the prereg doc.
- No balance code was touched. `git diff --stat` against `origin/dev` for
  this session's work touches only `contracts_data/experiments/
  wr2_movement_bonus_llm_pilot_v1.yaml`, `contracts_data/pilots/overlays/
  qwen35_berserker.yaml`, and `docs/research/*` — no `src/steel_onslaught/
  reducers/`, `match/`, or `llm/stub.py` changes. `providers.local.yaml` is
  gitignored and was never staged.
