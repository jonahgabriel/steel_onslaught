# Card System — RoboRally-style programmed randomness (design)

> **Status:** design locked (2026-07-03), dispatch AFTER the terrain/dynamics
> workflow lands. Companion to `2026-07-02-llm-pilot-plan.md` and
> `2026-07-02-pressure-deck-ui-design.md`.
> **Operator brief:** "a card system to add some randomness… think RoboRally.
> Make sure all card mechanics are node based as well — just like everything
> else."

## Binding principle: everything is CONTRACT + NODE + HANDLER

No bespoke card engine, no manager/dealer service, no hidden state. Cards are
**data contracts**, dealing is a **pure compute node**, register execution is
a **reducer node**, every card state transition is an **event in the
append-only ledger**, and the UI renders **projections of those events**.
Replay validity is untouched by construction — a card match replays from its
ledger exactly like any other match.

## Why this fits (assessment summary)

- **Zero determinism conflict.** Shuffles/deals are seeded pure functions
  (the existing `MatchRng` pattern — pure in `(seed, tick, seat, kind)`).
  Same seed ⇒ same deals ⇒ byte-identical state. Deals are ledger events, so
  replay and the golden chains hold with no gate changes.
- **The programming phase is made for LLM pilots.** `PLAN_COMMITTED` carries
  the model's programmed register sequence AND its rationale; execution then
  shows intent colliding with the opponent's plan, terrain, and heat — the
  RoboRally drama, rendered natively by the event river as causation chains.
- **Composes with what exists.** Initiative (chassis agility + boiler) is the
  register-priority tiebreak. Terrain (just landing) is the board-element
  substrate — conveyors/pushers/hazards later are terrain-contract entries
  with fold rules. Redline heat locking registers maps onto the boiler
  economy; venting becomes a card decision.
- **Honest costs:** (1) largest action-model change yet — pilot seam, tick
  structure, all pilots, UI; (2) card luck raises match variance, so the
  learning loop's decisive-n effectively demands larger seed batteries, and
  deals MUST be dealt **by seat, not by pilot**, so side-swap symmetry in the
  evaluator survives. Both are design inputs here, not later surprises.

## Node decomposition

| Piece | Primitive | Where |
|---|---|---|
| Card definitions | CONTRACT (data) | `contracts_data/cards/*.yaml` — id, category (movement/rotate/attack/vent/special), priority (int, unique per card instance rank), typed effect params, heat_cost |
| Deck composition | CONTRACT (data) | `contracts_data/decks/*.yaml` — deck_id, card counts, plus `hand_size` and `register_count` fields (see Decision below); a loadout/chassis references a deck_id (heavier chassis ⇒ slower-priority-skewed decks, and later, per-deck hand/register asymmetry) |
| Dealer | **COMPUTE node** (pure) | `src/steel_onslaught/cards/contract.yaml` (`node_type: compute, purity: pure, idempotent: true` — the `contract_aggressive.yaml` template). Handler `DealerCompute`: seeded Fisher–Yates + draw, pure in `(seed, match_id, tick, seat, deck_state)`. It computes; the runner/reducer publishes. |
| Hand/plan lifecycle | EVENTS | `HAND_DEALT` (seat, card ids), `PLAN_COMMITTED` (ordered registers + rationale + confidence), `REGISTER_RESOLVED` (register index, card, outcome, priority order), `CARDS_DISCARDED`. Added as **first-class `SOEventType` members** the honest way (the `0f2d575` precedent): Python enum + TS mirror + Python-emitted parity fixtures + pinned-member-set test updated in the same change. No payload piggybacking. |
| Register execution | **REDUCER node** | `src/steel_onslaught/cards/reducer_contract.yaml` (`node_type: reducer`). Pure delta: folds all seats' `PLAN_COMMITTED` into per-register intent events in priority order (card priority desc; initiative as tiebreak). Integrates with `MatchStateFold` exactly like existing reducers. |
| Pilot seam | existing Protocol, extended | `ModelSOPilotObservation` gains `hand` (typed card refs; Phase 2 adds `registers_locked`). Phase 1: `decide()` must choose an action legal for the hand (REMAIN always legal). Phase 2: `program(observation, hand) → ordered registers`. LLM prompt lists the hand + priorities; stub/heuristic pilots choose by rule. |
| UI | projections only | Spec panels render hand/register strip; river renders `PLAN_COMMITTED` expanded like decisions (rationale quoted); register resolution rows chain to their plan via causation. Card faces = SVG asset-pack extension. Phase 1 spec panel also gains a played-card display beat: a play slot shows the card just played, flash/flipping on `CARDS_DISCARDED` + the decision's `card_id`; the last-played card stays visible until the next play. Pure projection, designed to evolve into the Phase 2 register strip. |

## Phase 1 — action deck (constrained per-tick choice; small)

Keep the per-tick loop. Deal H=5 per seat at spawn; each tick the pilot
chooses an action **from its hand** (played card → discard; draw 1 per tick,
seeded; seeded reshuffle when the deck empties). REMAIN is always legal.

- Changes: card/deck contracts, DealerCompute, `HAND_DEALT`/`CARDS_DISCARDED`
  events + parity, `observation.hand`, hand-constrained `available_actions`,
  all pilots (heuristic rule: best in-hand category per current tree branch;
  stub personas per doctrine; LLM prompt lists hand), UI hand strip.
- Payoff: kills degenerate spam equilibria (no infinite machine-gun), forces
  adaptation, immediate variety — and it is the plumbing Phase 2 needs.

## Phase 2 — programmed registers (the RoboRally payoff)

Round structure: every R=5 ticks, a **plan phase** — deal 7–9, program 5
registers, commit (`PLAN_COMMITTED` with rationale). Execution ticks resolve
register k for ALL mechs simultaneously in priority order (card priority
desc, initiative tiebreak) — movement conflicts and pushes resolve by that
order.

- **Damage/heat locks registers:** sustained redline locks register 5 (then
  4…); locked registers repeat their previous program (RoboRally's rule,
  adapted); a vent card in-hand is the way out. This welds the card system to
  the boiler economy instead of floating beside it.
- Board elements (conveyors, pushers, hazards) come later as terrain-contract
  extensions with fold rules — same substrate the obstacle work established.

## Explicitly designed-in constraints

- Deals by SEAT (side-swap symmetry for the evaluator's paired batteries).
- All randomness through the seeded pure-function pattern; the purity
  source-scan and AST tests extend to `cards/` (no wall-clock, no global
  random, no I/O in DealerCompute or the reducer).
- Both hands live in one ledger (single-observer record). The UI may hide the
  opponent's hand as presentation; the engine keeps no hidden state.
- Learning loop: Phase 1/2 ship WITHOUT card-policy tuning; the tuner's
  bounds design for card weights is a separate follow-on. Document the
  decisive-n variance tax in the determinism-boundaries doc when Phase 1
  lands.

## Decision (2026-07-03): action economy is contract data; asymmetry is an experiment

Operator brief: per-chassis action-economy asymmetry ("larger mechs play
fewer but stronger cards") is NOT a design change — it's a DATA EXPERIMENT
riding the contract surface already specified above.

- **`hand_size` and `register_count` are fields on the deck contract**
  (`contracts_data/decks/*.yaml`, next to the card counts), not constants.
  Phase 1 ships uniform `hand_size: 5`. Phase 2 ships `deal 7–9` /
  `register_count: 5` on every deck. `DealerCompute` and the
  register-execution reducer MUST read both from the deck contract — never
  hardcode H or R. Chassis already reference decks (Node decomposition
  table, above), so per-class asymmetry — e.g. an Ironclad deck with
  `register_count: 4` and a power-skewed card mix — is then a YAML-only
  theme-pack-style change (per the Drop-in extension model, below), measured
  by the paired-battery evaluator (win-rate delta per hand-size/register
  value); no code change. Deals-by-seat symmetry (Explicitly designed-in
  constraints, above) is unaffected: side-swap batteries swap pilots across
  fixed loadouts, not decks.
- **Empty-register rule.** Binds the moment any deck's `register_count` is
  below the round length of 5: missing registers auto-fill with REMAIN,
  emitted as an explicit `REGISTER_RESOLVED` carrying an auto-fill reason
  code, so ledger, river, and replay stay honest about why the register
  fired. Deliberately auto-REMAIN, NOT repeat-last: repeat-last is the
  heat-lock semantic (Phase 2, above), and the two must stay distinguishable
  in the ledger — an empty register from a short deck is not the same event
  as a locked register from heat.
- **Heat-lock interaction.** Redline locking counts down from the mech's
  CONTRACT `register_count` (not the global 5) and stops at a floor of 1 free
  register — chassis asymmetry plus heat can never reduce a mech to zero
  agency. When asymmetric decks are trialed, the evaluator must carry an
  explicit check for the compounding hazard: a big-boiler chassis on a
  short-register deck locks out sooner as a fraction of its already-small
  register count.
- **Balance caution.** Action economy is the strongest resource in card
  games — fewer plays must be compensated in deck power (priority skew +
  effect strength), or the asymmetric deck is just strictly worse. Values
  stay deferred to the card-policy tuning follow-on already named above
  (Explicitly designed-in constraints) — this decision fixes the mechanism,
  not the numbers.
- **Compensation channel: loadout/weapon power, not card-effect power.**
  When a deck trades registers away (heavy asymmetry experiment), the
  compensation lives in the WEAPON and CHASSIS contracts — which already
  encode the tiering: weapon contracts carry
  `compatibility.compatible_chassis_classes` (e.g.
  `weapon.siege.artillery_mortar`: damage 45, range 50, heavy-only) and
  chassis carry `max_module_slots` (scout 4 / hunter 6 / ironclad 8). Cards
  stay POWER-NEUTRAL VERBS ("fire slot N", "move", "vent") — no per-chassis
  card effects, so the balance surface stays in one place (weapon YAMLs) and
  decks never double-compensate what loadouts already pay for. Two
  evaluator watch-items when asymmetric decks are trialed: (a) big-weapon
  heat (mortar: 15 heat, 5-tick cooldown) stacked on fewer registers is the
  already-flagged heat-lock compounding hazard — heavy decks likely want a
  vent-heavier mix; (b) fewer, bigger swings raise match variance and
  therefore the decisive-n battery tax already documented.

## Drop-in extension model (operator, 2026-07-03: "plugins for themes and
battle mechanics — just handlers right?")

Yes — two tiers, both already half-built by this branch's conventions:

- **Theme / content packs = contracts only, zero code.** Personas, arenas,
  decks, cards, chassis, weapons, loadouts are all YAML data contracts loaded
  by registries (`PilotSpecRegistry`, persona registry, arena registry, card
  registry). A theme pack is a directory of YAMLs — drop it in, registries
  pick it up. UI theming the same way: the deck's palette is CSS variables;
  a theme contract can carry the variable overrides as data.
- **Battle mechanics = contract + handler — nothing else.** Every mechanic
  handler already declares itself via a colocated `contract.yaml` with
  `handler_routing.default_handler: "module:Class"` (the ledger/pilot/
  leaderboard pattern). A drop-in mechanic is a directory containing
  `contract.yaml` + the handler module implementing the seam it claims
  (PilotProtocol / reducer delta / card-effect / ProtocolLlmClient). The one
  missing piece is a **discovery registry**: scan a `plugins.d/` root for
  contract.yamls, import the declared handler, validate it against the
  declared archetype's protocol (fail fast on mismatch), and wire its
  subscribe/publish topics on the in-process bus. No base classes, no plugin
  framework — contracts + handlers + the existing bus, per canonical doctrine.

Two non-negotiables the discovery registry must enforce:

1. **Replay honesty.** `MATCH_STARTED` records the active plugin contract ids
   + content hashes. Replaying a ledger on an install missing (or differing
   from) a recorded plugin fails LOUDLY — never silently re-fold with
   different mechanics.
2. **Archetype honesty.** A plugin contract's declared
   `node_archetype`/`purity` is enforced: compute/reducer plugin handlers get
   the same source-scan/AST purity gates as the built-ins; only effect
   plugins may do I/O. A "theme" that ships code is rejected — themes are
   data.

## Person vs AI (operator, 2026-07-03) — the Phase 2 payoff

A human player is just another PILOT behind the existing Protocol seam — a
`HumanPilot` handler whose `program(observation, hand)` is fed by UI ingress
instead of a model call. No new primitive.

**Sequencing decision: human play lands AFTER Phase 2 registers, not
before.** The per-tick Phase 1 loop would force real-time input deadlines
(twitch plumbing) — wrong shape for a person. The Phase 2 plan phase is async
by nature: the engine pauses at the plan phase, the AI seat commits
instantly, the human programs registers at leisure and commits, then the 5
execution ticks resolve both plans in priority order. RoboRally is a board
game; registers make person-vs-AI turn-based for free.

**Replay honesty via the existing LLM-evidence precedent.** Human choices are
the same class as LLM completions — non-deterministic external input recorded
as first-class ledger events. Replay reads the recorded `PLAN_COMMITTED`; it
never re-solicits input. Determinism boundaries do not move.

**Required plumbing, in order:**

1. The bridge grows an input lane. The WS is already bidirectional but the
   deck is today a PURE projection that never publishes; the human seat
   thin-publishes a plan-commit command and an ingress handler validates it
   onto the in-process bus (canonical thin-publisher + ingress pattern, never
   a bespoke endpoint). The existing backlog item "LIVE chip semantics for
   genuinely live matches" is prerequisite plumbing here — a human match is
   by definition live.
2. `HumanPilot` handler implementing the pilot Protocol.
3. The already-planned register strip UI becomes writable for the human seat
   (drag cards to registers + commit button).

**Evaluator hygiene.** Human matches are out-of-battery — flagged by pilot
kind, never mixed into paired learning batteries.

**Demo note.** Human vs an LLM persona is the showcase — the opponent
explains its committed plan in the event river after each round resolves.

Human match ledgers double as exemplar sources for the learning loop — see
2026-07-03-exemplar-cross-pollination-design.md.

**Refinement (operator, 2026-07-03): CLI human pilot is a Phase-1-compatible
quick path.** The original sequencing (human play after Phase 2) was about
BROWSER play — the plan phase makes it turn-based over the WS input lane. But
the match engine is synchronous: it BLOCKS on each pilot's `decide()`. A
`HumanPilot` implementing the existing pilot Protocol, whose `decide()`
prompts in the terminal (hand with categories/priorities, REMAIN always
legal, same in-hand legality validation as the LLM pilot), needs NO bridge
changes and has no real-time pressure — the match waits. `so play --seat b`
records a normal ledger; human decisions are recorded events (replay honesty
unchanged); pilot kind flagged human so those matches never enter learning
batteries; the ledger doubles as a human exemplar source (cross-ref the
exemplar doc line above). Browser-interactive play (clickable hand/register
strip) still rides Phase 2 + the input lane — unchanged.

## Execution order (dispatch after terrain lands)

1. **Contracts + dealer + events** (backend): card/deck contracts (including
   `hand_size`/`register_count` fields, see Decision above), `DealerCompute`
   + contract.yaml, four event types end-to-end (enum, TS mirror,
   Python-emitted fixtures, parity + pinned tests), fold no-op cases.
   Contracts, `DealerCompute`, and the register-execution reducer all read
   `hand_size`/`register_count` from the deck contract — never hardcoded.
2. **Phase 1 pilots + UI**: observation.hand, hand-constrained decisions in
   all pilots, hand strip in spec panels, river rows for deals/discards.
3. **Phase 2**: plan phase + register reducer node + priority execution +
   heat locks; `PLAN_COMMITTED` river rendering; register strip UI.
4. **Demo + verification**: fresh multi-match ledger (stub + one real-model
   match), screenshot-verified per the now-standing rule (pixels, not
   selectors).
