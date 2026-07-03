# Exemplar cross-pollination (design note)

> **Status:** design note, not yet dispatched. Companion to
> `2026-07-02-llm-pilot-plan.md` (the learning loop, `so learn-experiment` /
> `so run-adaptation`, context arms), `2026-07-02-determinism-boundaries.md`
> (LLM matches as recorded external input), and `2026-07-03-card-system-design.md`
> (Person vs AI — human `PLAN_COMMITTED` as a first-class ledger event).
> **Operator brief (2026-07-03):** "use human based event sequences in the
> experimentation portion of the game, see if human events given as examples
> to AI change future strategies, like cross pollinating different model
> events to each other."

## 1. Thesis + prior evidence

Feed an LLM pilot exemplar traces from a source OTHER than itself — human
play, a different model, a different persona — and measure whether its
future strategy changes. This is a new axis on top of the existing context
arms (`llm/context_arms.py`), not a new mechanism: `llm_exemplar` already
injects promoted lineage records; this generalizes "exemplar" beyond
tuner-candidate lineage to full match traces, and beyond same-model history
to cross-source traces.

**Prior in-house evidence.** The operator's context-matrix experiments
(5-factor matrix, GLM-4.5, see memory `project_context_matrix_v3_findings.md`)
found that exemplars were the single strongest LLM behavior stabilizer of
the five factors tested — stronger than raw instructions (CLAUDE.md was
actively harmful in that matrix). That result was measured on a different
task shape (agentic coding), not combat decision-making, and it measured
*stabilization* — reduced variance / attempt-1 convergence — not
*improvement* against an opponent. It is prior, not proof, for this domain.

**The open question is directional, and unresolved by anything shipped so
far:**

- **Imitation vs improvement.** Does a pilot fed a winning opponent's
  exemplar trace start playing *like* that opponent (imitation, convergent
  strategies, reduced diversity), or does it synthesize a *better* strategy
  that beats the exemplar's source (improvement)? These are different
  outcomes requiring different metrics (§6).
- **Does reasoning transfer, or only surface action patterns?** A trace
  carries the source's chosen actions; whether it carries *transferable
  reasoning* depends on whether the trace includes rationale text (models)
  or is action-only (human, unless annotated — see §5). An action-only
  exemplar can only teach "what," not "why."

Nothing in this note assumes an answer. The harness this design describes
exists to produce one, cheaply, on infrastructure that already exists.

## 2. Why the substrate makes this cheap

Every pilot kind — stub, heuristic, `llm`, and (once Person-vs-AI lands) a
human `HumanPilot` — emits the SAME event types into the same append-only
ledger: `PILOT_DECISION_MADE` today (`events/envelope.py`), and
`PLAN_COMMITTED` once the card system's Phase 2 register-plan events land
(card doc, Node decomposition table). An **exemplar is a ledger slice** —
one or more decision/plan events plus their surrounding observation and
resolution outcomes — with **provenance carried as metadata, not as a
different shape**. A human decision and a Qwen3.6 decision are structurally
identical rows; only the `pilot_kind`/`model_id`/`persona_id` provenance
fields on the match differ.

That means **one extractor serves every axis**, because the axes are all
the same operation (slice ledger → filter by provenance → format for
prompt injection) parameterized differently:

| Axis | Source filter | Target |
|---|---|---|
| human → AI | `pilot_kind == human` | any `llm` pilot's prompt |
| model A → model B | `model_id == A` | `llm` pilot with `model_id == B` |
| persona → persona | `persona_id == P1` | `llm` pilot with `persona_id == P2` (§5 flags the conflict case) |

No new harness. This rides `so learn-experiment` / `so run-adaptation`
(`cli/experiment.py`, `cli/adaptation.py`) as a **new exemplar-source axis**
on the existing arm/context-assembler pattern
(`llm/context_arms.py`) — the same way `llm_replay_trace` and
`llm_decision_diff` already pull typed slices out of match ledgers
(SQLite) and the fold. Human traces are not hypothetical future plumbing:
they exist *because* the Person-vs-AI plan (card doc, §"Person vs AI")
already makes human plans first-class recorded `PLAN_COMMITTED` events —
the same replay-honesty precedent as LLM completions (determinism-boundaries
doc, "recorded external input"). This note is the consumer of that
producer, not a duplicate of it.

## 3. Exemplar packs are CONTRACTS

Per the binding principle running through this branch (contract + node +
handler, no bespoke engine): an **exemplar pack is data, not code.**

- **Exemplar contract (data):** `contracts_data/exemplars/*.yaml` —
  `pack_id`, a list of ledger-slice references (`match_id` + event-id range,
  or explicit event-id list), `provenance` (`pilot_kind`, `model_id`,
  `persona_id`, or `human`), and a `content_hash` over the extracted slice
  (replay-honesty precedent, §4).
- **Extraction is a pure COMPUTE node** over a ledger: given a pack's
  ledger-slice references, materialize the formatted exemplar text. Pure in
  `(ledger, slice_refs)` — same purity discipline as the rest of the
  learning surface (source-scan bans on wall-clock/global-random already
  cover `llm/`; extraction lives there or beside it under the same gate).
- **Injection is prompt assembly in the LLM pilot** — a new context-arm
  variant (or an orthogonal axis composed with the existing arms) that
  reads the pack contract and appends its formatted content to the persona
  prompt, contract-selected exactly like `endpoint_ref`/`provider` are
  today.
- **Which packs a pilot sees is experiment config, never code.** A pilot
  spec or an experiment-run config names a `pack_id` (or a list, or a
  sampling policy over a set — §5); nothing about which exemplars flow into
  a match is hardcoded in `llm/pilot.py` or `llm/tuner.py`.

## 4. Two non-negotiables

Mirrors the discovery-registry non-negotiables in the card doc's Drop-in
extension model — same shape of hazard, same fix.

1. **Replay honesty.** `MATCH_STARTED` records the active exemplar pack ids
   + their `content_hash`es. An exemplar-fed match is never confusable with
   a clean one — replaying a ledger whose recorded pack ids/hashes are
   missing or differ from what's installed must fail loudly, never silently
   re-fold with different (or absent) exemplar content. This is the same
   discipline `PLAN_COMMITTED`/`PILOT_DECISION_MADE` already get for LLM
   completions: recorded external input, not re-solicited on replay.

2. **No silent feedback loops.** Exemplar-fed matches NEVER auto-enter the
   exemplar pool. This is not a style preference — it is strategy collapse,
   the game-scale analogue of a model training on its own outputs. A pilot
   fed its own (or its lineage's) prior outputs as exemplars, whose outputs
   then become tomorrow's exemplars, converges toward whatever the loop
   happens to reinforce, decoupled from actually winning. **Pool curation is
   explicit** (an operator or an explicit promotion step adds a match's
   slice to a pack contract — never automatic), and **provenance chains are
   recorded** so any exemplar's ancestry is auditable: if pack B was built
   from a match that itself consumed pack A, that lineage is a field on B's
   contract, not reconstructed after the fact from ledger archaeology.

## 5. Design decisions to make at dispatch time (open)

These are named honestly as unresolved, not pre-decided:

- **Human rationale capture.** A human's `PLAN_COMMITTED` has no
  `rationale` field populated the way an LLM's does — a human does not
  narrate their reasoning by construction. Three options, undecided:
  (a) an optional post-plan annotation UI where the human types a reason
  (adds friction to the Person-vs-AI plan phase); (b) leave `rationale`
  null and let the exemplar be action-only (loses the "why," per §1's
  reasoning-transfer question); (c) LLM-caption the human trace after the
  fact (an LLM narrates a plausible rationale for the human's recorded
  actions). Option (c) produces a **HYBRID exemplar** — human actions,
  synthetic reasoning — and MUST be flagged as such in the pack's
  provenance metadata (never presented as an unmodified human trace).
- **Persona-exemplar conflict.** Feeding a sniper persona a berserker's
  exemplar trace (opposed play style) is not a bug to prevent — it is
  itself an experiment axis. Both the target pilot's `persona_id` and the
  exemplar pack's source `persona_id`/`pilot_kind` must be recorded on every
  run for attribution, so a result can be traced to "sniper learning from
  berserker" specifically rather than collapsed into an undifferentiated
  "exemplar ON" bucket.
- **Exemplar selection policy per match.** Fixed pack (same exemplar set
  every match in a battery) vs seeded sample (a subset drawn per match).
  If sampled, the sampling MUST go through the existing seeded pure-function
  pattern (`MatchRng`-style, pure in `(seed, match_id, ...)`) — no ad hoc
  randomness, consistent with every other stochastic input in this codebase.

## 6. Measurement

Two measurement layers, because win rate alone cannot answer §1's question.

**Paired batteries (existing evaluator, no new machinery).** Exemplar
ON/OFF and source-A-vs-source-B, run on identical seeds/loadouts per the
existing paired-seed-battery pattern (`cli/adaptation.py`'s McNemar-test
harness is the direct precedent). Headline: win-rate delta.

Running this continuously, at pre-registered battery sizes large enough to
be statistically honest, is a separate concern from the measurement itself
— see `2026-07-03-battery-statsig-design.md` for the resumable runner and
CI-based decisiveness this section presumes.

**Behavioral-drift metrics computed from the ledger (new, because win rate
cannot distinguish "got better" from "became the exemplar").** A pilot that
converges on its exemplar source's exact play pattern and *also* wins more
is ambiguous between imitation-that-happens-to-work and genuine
improvement; a pilot that wins the *same* amount but plays differently is
missed entirely by win-rate deltas. Two ledger-derived metrics close that
gap:

- **Action-category distribution divergence** — compare the target pilot's
  per-match action-category histogram (movement/attack/vent/etc., already
  typed on `PILOT_DECISION_MADE`/`PLAN_COMMITTED`) against both its own
  pre-exemplar baseline and the exemplar source's histogram. Converging
  toward the source's distribution is the imitation signal; diverging from
  both while still winning is the improvement signal.
- **Engagement-range profile per persona** — derived from position/range
  telemetry already in the ledger, bucketed by persona. Detects strategy
  shift (a sniper's exemplar-fed opponent starting to fight at closer range)
  independent of whether the win-rate delta is significant.

**Variance tax.** The card system's Phase 2 already documents a
decisive-n/variance tax from card-luck (card doc, "Honest costs" and the
Phase 2 decisions). Exemplar experiments compound with that once they run
on card-system matches — battery sizes for combined exemplar × card-variance
experiments must be set from the compounded variance, not from the
pre-card baseline. Sequencing note (§7) is what makes that combination
possible at all.

## 7. Sequencing

- **Depends on card Phase 2** for plan-phase exemplars (`PLAN_COMMITTED`
  does not exist until Phase 2 lands — card doc, Node decomposition table)
  and for human traces generally, since human play is sequenced *after*
  Phase 2 registers in the card doc's Person-vs-AI plumbing order.
- **Depends on Person-vs-AI plumbing** (bridge input lane, `HumanPilot`,
  writable register strip — card doc §"Required plumbing, in order") for
  any human-sourced exemplar pack. No human traces exist before that ships.
- **Model-to-model cross-pollination needs NEITHER.** `PILOT_DECISION_MADE`
  with `rationale` is already in the ledger today, for every landed LLM
  match (llm-pilot-plan Rev 5: "live cross-model match proven,
  Qwen3.6-35B berserker vs Qwen3.6-27B sniper... genuine strategic
  rationale stored in the ledger"). Extraction (§3) and injection (§3) are
  the only new pieces required to run this axis; nothing about the plan
  phase or human input is a prerequisite.

**Cheapest first experiment, runnable on today's build:** extract
qwen35's decision trace from an existing (or freshly-run) match and inject
it into qwen27's prompt as an exemplar, and the reverse — qwen27's trace
into qwen35's prompt — on the current real-model matches already proven
live. This is a Phase-0 probe: no new event types, no new pilot archetype,
no card-system or human-input dependency. It answers §1's imitation-vs-
improvement question in the cheapest possible slice before any of the
harder (human, hybrid-rationale) exemplar sources are plumbed.

Frontier providers via contract overlays
(`2026-07-03-frontier-provider-matrix.md`) widen this to a fourth axis: not
just model-to-model among today's local endpoints, but local-vs-frontier
(Gemini/GLM/OpenRouter vs qwen35/qwen27/deepseek) — same extractor, same
provenance-filter table in §2, new `pilot_kind`/`provider` values in the
source-filter column.
