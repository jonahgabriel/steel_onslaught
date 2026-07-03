# Frontier provider matrix (design note)

> **Status:** design note, not yet dispatched. Companion to
> `2026-07-02-llm-pilot-plan.md` (provider registry precedent, `providers.yaml`),
> `2026-07-03-exemplar-cross-pollination-design.md` (the learning-loop consumer
> of frontier-vs-local traces), and `2026-07-03-card-system-design.md`
> ("Person vs AI" — the same thin-publish/ingress input-lane pattern this note
> reuses for match launch).
> **Operator brief (2026-07-03):** "make models selectable from a dropdown —
> we have Gemini Vertex, GLM (api key) and OpenRouter — to test local vs
> frontier and see if recorded events from frontier models help local models
> learn. Everything should be doable through contract overlays."
> **Operator decision (2026-07-03):** "don't use gemini, use glm — gemini is
> constantly having outages." Gemini is REJECTED as a provider row on
> reliability grounds, superseding the "Gemini Vertex" item in the brief
> above. GLM (`glm-5.2` family, direct z.ai, already shipped and keyed) is
> the PRIMARY frontier provider; OpenRouter (free-tier) remains for breadth.
> See §3.

## Core principle

**Selection is an OVERLAY, not a file explosion.** Base contracts stay
canonical; an overlay is a small pure-data YAML that swaps specific fields
(provider binding, model id, timeout, max_tokens) onto a base contract at
composition time. The matrix is: base persona pilots (berserker, sniper —
already exist) **×** one small overlay per provider (`glm.yaml`,
`openrouter_<model>.yaml`, `qwen35.yaml`, `deepseek.yaml`) — NOT a
pilot file per model × persona.

**This principle is not aspirational — the file explosion it forbids is
already visible in the repo today.** `contracts_data/pilots/llm_qwen27.yaml`
is byte-identical to `llm_sniper.yaml` except `id`, `display_name`, and
`parameters.provider: qwen27`. `llm_deepseek_sniper.yaml` is the same pattern
against the sniper persona again. `ModelSOLlmPilotParams`
(`contracts/pilot.py`) declares exactly two fields — `persona`, `provider` —
with `extra="forbid"`. That is the entire variation surface between every LLM
pilot file that exists. Six near-duplicate files today for two personas × three
providers; a GLM/OpenRouter matrix on top of that under the current
one-full-file-per-combo pattern would be a dozen more copies of the same nine
lines. The overlay mechanism below exists to stop that growth curve.

## 1. Thesis

Local-vs-frontier is a contracts+overlays experiment, not a UI feature. Every
LLM decision already publishes evidence into the append-only ledger via
`LlmCompletionEffect` (`llm/effect.py` binding, `llm/pilot.py::bind_bus`):
`llm_completion_requested` carries `persona`, `llm_completion_resolved`
carries the API-returned `model` id and token counts. The river renders both
(`frontend/src/lib/river.ts`: `"LLM request · {persona}"`,
`"LLM resolved · {model} · {prompt}→{completion} tok"`). So every frontier
match is automatically a provenance-tagged exemplar source without any new
plumbing — the frontier-to-local axis of the exemplar cross-pollination
design's model-to-model row (§2 of that doc). One correction to the brief's
phrasing: the ledger does not today record a literal `provider_id` field on
the completion events, only `persona` (request) and the resolved `model`
string (resolution) — sufficient to distinguish frontier from local runs by
model id, but if provider-level (not just model-level) attribution matters to
the exemplar pack's provenance metadata, that is a one-field payload addition,
noted here rather than assumed.

## 2. Overlay mechanism (the one real design item)

**Resolution order:** base contract ← overlay ← invocation args. Overlays are
pure data, validated against the same contract schema as the field they
touch; composition happens at load time, in a composition/registry layer, not
scattered across call sites. `so run` gains an `--overlay` flag (repeatable).

**Does this exist today? No — verified by grep, not assumed.** `grep -rin
overlay` across the repo surfaces exactly two things, neither of which is a
composition mechanism:

1. `llm/experiment.py::routing_overlay_hash(provider) -> sha256(f"routing:{provider}")`
   — a stable-hash placeholder for an ROI-row provenance field, keyed by the
   provider id *string*. It hashes a label; it does not load, merge, or
   validate an overlay file.
2. Prose in `2026-07-02-llm-pilot-plan.md` referring to "the platform's
   registry + overlay mechanism" — that is **omnimarket's** delegation-backend
   resolution mechanism, a different system this game's pilot/provider
   resolution does not route through. `PilotSpecRegistry.resolve()`
   (`contracts/pilot_registry.py`) and `load_providers()`
   (`llm/client_http.py`) are both local, standalone lookups — full-spec by
   id, or the MVP archetype-substring fallback. There is no field-level merge
   logic anywhere in this call path.

**So the overlay mechanism must be built.** Scope, kept small on purpose:

- **What an overlay touches.** For the LLM archetype, the entire mutable
  surface is `parameters.provider` on `ModelSOPilotSpec` — confirmed above,
  `ModelSOLlmPilotParams` has exactly `persona` + `provider` and forbids
  extra fields. An overlay for this axis is therefore a one-field patch:
  `{ provider: <provider_id> }`, applied on top of a base persona pilot
  (`llm_berserker.yaml`, `llm_sniper.yaml`, or a new `llm_opportunist.yaml`
  if that persona gets its own base file). `temperature` stays
  persona-owned (`contracts_data/pilots/personas/*.yaml`) and is
  deliberately out of the overlay's reach — it is a behavioral-asymmetry
  knob, not a provider-selection knob.
- **Composition is a pure function**, `compose(base: ModelSOPilotSpec,
  overlay: dict) -> ModelSOPilotSpec`: re-validates the merged dict through
  the existing frozen `ModelSOPilotSpec`/`ModelSOLlmPilotParams` models, so
  an overlay can never produce an invalid spec — the same fail-fast
  discipline the pilot contracts already enforce, applied to the merge step
  instead of only the base load.
- **Overlay files are minimal**, not full pilot specs: `{ target:
  pilot.llm.berserker, parameters: { provider: glm-5.2 } }`. No `id`,
  `display_name`, `lineage`, or `archetype` duplication — those come from the
  base.
- **`--overlay` on `so run` is new.** Today's `--llm-provider` flag
  (`cli/main.py`) is `click.Choice(["stub", "openai-compat"])` — narrower
  than `providers.yaml`'s actual registry (it cannot even select `qwen35`,
  `qwen27`, `deepseek`, or any `glm-*` entry by flag today; those are only
  reachable by hand-authoring a full pilot spec file, which is exactly the
  file-explosion pattern this note replaces). `--overlay <ref>` (repeatable,
  one for A's pilot / one for B's) is the smaller, correctly-scoped
  replacement surface.

## 3. Provider entries (policy-pinned)

Provider-level entries are pure data in `providers.yaml` — this layer already
exists and needs no engine change (§4). Endpoints are COMPLETE, verbatim URLs
per the repo's own doctrine (`client_http.py` posts `endpoint_url` byte-for-
byte, no rstrip/append).

- **Gemini — REJECTED (2026-07-03, operator decision).** "don't use gemini,
  use glm — gemini is constantly having outages." This is a reliability
  rejection, not a walk-back of the earlier architecture analysis: the
  brief's API-key/OpenAI-compatible Gemini-API integration point
  (`https://generativelanguage.googleapis.com/v1beta/openai/chat/completions`,
  drop-in for `client_http.py`, no new client code) was technically viable.
  It is rejected anyway, on operational grounds, layered on top of an
  earlier one. **True Vertex (service-account auth) was already rejected on
  architecture grounds — folded into this same line item.** The brief says
  "Vertex" but the described integration point (API key, OpenAI-compatible
  endpoint) is the Gemini API, not Vertex AI's service-account/IAM auth
  model; Vertex would need a second, incompatible auth path (`google-auth`,
  service-account JSON, no bearer-token header) for zero benefit over the
  API-key endpoint at this scale. **Net: no Gemini row, no Vertex row** —
  neither survives, for two independent reasons (architecture, then
  reliability).
- **GLM — PRIMARY frontier provider.** Already shipped. `providers.yaml` has
  `glm-5.2`/`glm-5.1`/`glm-5`, all direct to
  `https://api.z.ai/api/coding/paas/v4/chat/completions` with
  `api_key_env: LLM_GLM_API_KEY` — never a paid aggregator, per the repo's own
  routing-doctrine comment in that file. Nothing to add here beyond an
  overlay YAML naming one of the existing `provider_id`s (`glm-5.2` family).
  With Gemini rejected, GLM is the frontier row this matrix runs against by
  default.
- **OpenRouter.** FREE models only (org policy —
  `feedback_openrouter_only_for_free_models`). Endpoint:
  `https://openrouter.ai/api/v1/chat/completions`, `api_key_env:
  OPENROUTER_API_KEY`. **Which model ids are free is not pinned in this
  note** — OpenRouter's free-tier catalog changes; hardcoding a model id here
  would go stale. Pin the exact free model id(s) at dispatch time against
  OpenRouter's live model list, not from this document. Secondary to GLM —
  a breadth/comparison row, not the primary frontier signal.
- **qwen35 / deepseek.** Already shipped in `providers.yaml`
  (`qwen35`, `deepseek`, and `qwen27` — timeout/max_tokens tuned with
  measured-latency evidence comments, deepseek's 120s/2048-token ceiling
  being the precedent this note's OpenRouter entry should match if
  probing surfaces similar reasoning-model latency). These need zero new
  provider rows — only an overlay YAML referencing the existing
  `provider_id`.

## 4. Secrets: `api_key_env`, never literals — already built, not a new engine change

**Correction to the brief's framing.** The brief describes this as "provider
entries gain optional `api_key_ref`... client resolves the value at the
effect boundary... fail fast on missing key" as if it were new work. It
already exists, under the name `api_key_env`: `ProviderEndpoint.api_key_env`
(`client_http.py`) names an env var; `OpenAICompatibleClient
._resolve_auth_header()` reads it at call time and raises before any network
call if it is unset/empty (`missing_api_key`, fail-closed, no
unauthenticated request). The GLM entries already exercise this path today
(`LLM_GLM_API_KEY`). OpenRouter entries need `OPENROUTER_API_KEY` — same
mechanism, no code change, just one new `providers.yaml` row plus the
operator populating that env var. (Gemini is rejected, §3 — no
`GOOGLE_API_KEY` wiring needed.)

**Net effect on scope:** the secrets layer is not an engine change at all.
**Overlay composition (§2) is the only real engine change this note
proposes.** Everything else — provider entries, overlay YAMLs, api key wiring
— is data an operator or agent adds to existing contract surfaces.

## 5. The dropdown decision

Selection-for-VIEWING already exists (the match picker browses recorded
matches). Selection-for-RUNNING — choosing a provider before a match starts —
is match *configuration*, and configuration is data: a dropdown item IS an
overlay id, not a new parameter threaded through new code.

**Decision:** the run-config dropdown rides the person-vs-AI bridge input
lane once it lands (card doc, "Required plumbing, in order" — WS thin-publish
+ ingress-node validation, no bespoke endpoint). The match-launch command
carries overlay refs; the ingress handler validates and composes them via §2;
`MATCH_STARTED` records the resolved contract content hashes (base pilot spec
hash + each overlay id/hash) so a replayed ledger can never silently re-fold
with a different model binding — the same replay-honesty precedent the card
doc's plugin-discovery section and the exemplar doc's exemplar-pack section
both already commit to. **This is a real gap today, not a hypothetical one to
guard against speculatively:** `MATCH_STARTED`'s current payload
(`match/runner.py`) is `seed, max_ticks, mechs, arena` — no pilot spec id, no
provider id, no content hash of anything. Recording resolved overlay hashes
on `MATCH_STARTED` is new work, in scope for §7(a).

**Explicitly rejected:** a bespoke REST config endpoint. Every other write
path in this codebase is thin-publish + ingress + bus; a dropdown is not a
reason to open a second one.

**Until the input lane lands,** the matrix runs via `so run --overlay`; the
picker browses the resulting ledgers same as any other recorded match.

## 6. Learning loop tie-in

Frontier ledgers become exemplar packs, using the exemplar cross-pollination
design's contract format (`contracts_data/exemplars/*.yaml`) unchanged — this
note adds a *source*, not a new pack shape. First experiment once providers
land: frontier-trace exemplars (GLM primary, OpenRouter-free for breadth) injected into
LOCAL pilots (qwen35/qwen27/deepseek) on the existing per-tick build, paired
batteries + the exemplar doc's behavioral-drift metrics (§6 there: action-
category distribution divergence, engagement-range profile) — not win-rate
alone, for the same imitation-vs-improvement reason that doc already argues.
Cost note: matches run 15-40 decisions per side (llm-pilot-plan precedent), so
metered frontier calls per match are cheap even across a multi-provider
matrix.

## 7. Sequencing

- **(a) Overlay composition + `MATCH_STARTED` resolved-hash recording.**
  The one real engine change (§2, §5), TDD-first per repo standard. No
  `api_key_env`/secrets work needed (§4 — already shipped).
- **(b) Provider entries + per-provider overlay YAMLs + smoke probe each
  endpoint.** No Gemini smoke probe — GLM (primary), OpenRouter, and
  qwen35/deepseek are the matrix (§3). `glm.yaml`, `openrouter_<model>.yaml`
  (model id pinned at dispatch time, §3), `qwen35.yaml`, `deepseek.yaml`.
  Probe each live endpoint once (latency/token-shape characterization,
  deepseek's `providers.yaml` comment block is the precedent for what
  evidence that probe should capture) before trusting a timeout/max_tokens
  value.
- **(c) One recorded match per frontier provider**, ledger + screenshot
  verified per the standing pixels-not-selectors rule.
- **(d) Matrix batteries via `learn-experiment`**, per §6.
- **(e) Dropdown arrives with the person-vs-AI input lane** (§5) — not
  before; there is no bespoke config endpoint to build early to unblock it.

**Dispatch (a)+(b) only AFTER the in-flight card Phase 1 gate commits.**
Verified against live `git status` in this worktree, not assumed: card
Phase 1 is mid-flight here and already has `M src/steel_onslaught/llm/pilot.py`
dirty (the LLM pilot's `decide()`/hand-constrained-response seam, shared with
whatever this note's overlay-composition work would touch). `providers.yaml`
and `client_http.py` are not currently dirty from the card workflow, but
`llm/pilot.py` and the overlay/composition layer this note proposes sit
immediately adjacent to it. Two uncoordinated workstreams editing the same
pilot-resolution seam before either commits is exactly the collision this
sequencing note exists to prevent — providers.yaml/client_http.py/overlay
work from this note stays quiet in this worktree until the card Phase 1
commit lands.
