# Can a model find an earlier move in a game log?

The offline check gives the lookup the right turn ID and measures how often the evidence fits. The live check lets the model choose what to read and grades its answers. Both use 5v5 games. Neither measures whether retrieval increases a team's win rate.

## Recount both studies

From this directory, run the following with Python 3.12 or newer and uv. The [checker](check_ledger.py) uses the standard library, reads five local files and makes no network or model calls.

```sh
uv run --offline --no-project --no-cache python -I -B check_ledger.py
```

The script rebuilds each result before comparing it with the expected totals. An inconsistency stops the check with a nonzero exit. Check the distribution's file hashes separately to detect changes that leave totals unchanged.

## Reachability with the correct turn ID supplied

[positions.csv](positions.csv) gives each decision's base input and allowed history, oldest first. [turn-costs.csv](turn-costs.csv) gives estimated token lengths for 170 team turns. For example, `C2.B11` means game C2, Blue, turn 11. The 150 decisions exclude opening turns. The study notes report six complete games and four partial games. These tables show ten game IDs but omit completion flags.

Each pair of a position and one earlier turn in its history gives a probe. The question asks where the first friendly unit in sorted order started on that turn. There are 4,282 overlapping probes. Longer histories contribute more. The correct earlier turn ID is supplied, so this is an upper bound on what can be reached under the packing rules. It says nothing about retrieval accuracy.

1. Subtract the observed base input, the largest question cost at this position and a 240-token reply allowance from the budget. A position qualifies when this leaves at least zero tokens.
2. Add whole records newest first until the next would exceed the remaining space. Full and compact use their respective columns. Tagged adds one index entry per turn and reserves room for the largest single compact record in the retained set.
3. Adaptive reserves room for the largest single field in the allowed history, then adds one directory entry per game, newest first. Every prior turn in an included game is reachable. The offline field lookup differs from the movement view in the live test.

| Budget | Eligible positions / 150 | Full | Compact | Tagged | Adaptive |
|---:|---:|---:|---:|---:|---:|
| 2,048 | 121 | 24 | 152 | 385 | 3,550 |
| 4,096 | 150 | 394 | 1,437 | 4,282 | 4,282 |
| 8,192 | 150 | 1,036 | 3,299 | 4,282 | 4,282 |
| 16,384 | 150 | 2,146 | 4,282 | 4,282 | 4,282 |
| 32,768 | 150 | 3,909 | 4,282 | 4,282 | 4,282 |
| 131,072 | 150 | 4,282 | 4,282 | 4,282 | 4,282 |
| 1,000,000 | 150 | 4,282 | 4,282 | 4,282 | 4,282 |

Each method counts reachable probes out of all 4,282, including those from ineligible positions in the denominator.

## Live recall and scoring

[turns.json](turns.json) is the frozen, sanitized view of the 53 Blue turns before `C2.B11`. Each turn lists starting squares, the units whose moves were blocked and a stop flag. The checker verifies the references against the matching position, then finds the first blocked move in each of the three games below. These are the questions restated for readers.

| Question | First turn | Required units and starting squares |
|---|---|---|
| In A1, when was Blue first blocked and where did each affected unit start? | A1.B4 | blue-4 (29, 25) |
| In B2, when was Blue first blocked and where did each affected unit start? | B2.B2 | blue-4 (28, 23) |
| In C2, when was Blue first blocked and where did each affected unit start? | C2.B9 | blue-3 (50, 32) and blue-5 (51, 31) |

[questions.json](questions.json) records each condition's budget, method, model label, call numbers, selection, shown turn IDs (`visible`) and normalized answers. Join IDs to [turns.json](turns.json) to inspect the relevant evidence. All three questions were asked together. A correct answer needs the exact turn, complete set of affected units and each starting square. A missing answer earns zero. To earn credit the answer also needs visible support.

- Full and compact show the most recent whole records that fit. All turns in the named game from turn 1 through the first blocked move must be visible. At 2,048, Luna correctly named the C2 move from turns 9–10 alone. It could not rule out earlier stops. This counts as one unsupported exact answer and earns zero.
- Tagged shows IDs and event tags first. The selector can request up to three records. The answer must include a stop supported by the selected record for that game. All three labels selected A1.B4, B2.B2 and C2.B9.
- Movement lets the selector choose a view. All selected the collision view. The original scorer requires the collision view and the correct visible turn. This checker also verifies that the exported view contains every blocked turn in the three named games. This view has a built-in advantage on movement questions.

## Per-call accounting

Join each list of call numbers to [calls.csv](calls.csv). Each game-text budget limits the estimated game content per call plus 240 tokens for a reply. It leaves the model's actual context window unchanged. Runtime counts cover the whole request, including cached input and the surrounding agent software. They do not determine charges. Game text below sums estimates across steps for **one** model. Input and output sum all steps across **three** serving labels. Each score is out of nine related observations on the same briefing.

| Budget | Method | Game text per model | Input | Output | Supported exact | Unsupported exact |
|---:|---|---:|---:|---:|---:|---:|
| 2,048 | Full | 1,660 | 48,153 | 85 | 0 | 1 |
| 2,048 | Compact | 1,803 | 50,419 | 135 | 3 | 0 |
| 2,048 | Tagged | 1,560 | 126,793 | 384 | 9 | 0 |
| 2,048 | Movement | 822 | 93,513 | 267 | 9 | 0 |
| 131,072 | Full | 39,255 | 146,466 | 237 | 8 | 0 |
| 131,072 | Compact | 9,958 | 74,128 | 237 | 8 | 0 |
| 131,072 | Tagged | 1,560 | 126,793 | 384 | 9 | 0 |
| 131,072 | Movement | 822 | 93,513 | 267 | 9 | 0 |

**Shared observations.** Both lookup methods fit the smaller budget already. Tagged calls 7–12 and movement calls 13–18 appear at both budgets. Each consecutive pair is one selection followed by one answer. Calls 1–6 and 19–24 cover the separate full and compact trials. Count each distinct ID once across both budgets to get 24 calls, 539,472 input tokens and 1,345 output tokens.

**Why both steps matter.** At 131,072, tagged game text fell from 39,255 to 694 + 866 = 1,560 per label, down 96.0%. Across labels, measured input fell by (146,466 − 126,793) / 146,466 = **13.4%**. At 2,048 the same tagged calls consumed 126,793 / 48,153 = **2.63 times** the input of clipped full history.

| Label | Full input at 131,072 | Tagged selection | Tagged answer | Tagged total | Change |
|---|---:|---:|---:|---:|---:|
| Luna | 48,692 | 44,313 | 17,100 | 61,413 | +26.1% |
| Terra | 49,321 | 15,824 | 15,875 | 31,699 | −35.7% |
| Astra | 48,453 | 16,816 | 16,865 | 33,681 | −30.5% |

For Luna, compare call 19 with calls 7 and 8. Counting only the answer omits 44,313 input and 101 output tokens. The counters cannot explain why selection was so large.

## Public method

See the [packing procedure](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/matrix.py#L45-L104), [answer key construction](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/recall.py#L33-L46), [movement view construction](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/recall.py#L98-L114), [selection and answer calls](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/recall.py#L140-L177), [original scoring](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/report.py#L19-L48) and [budget configuration](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/config.json). These links document the method at one public revision. The observations used here are the five files in this directory.

## Evidence boundaries

The five inputs come from the sanitized ledger export. The call table retains local study numbers and counters, with external identifiers removed. The export reports Qwen3 token estimates. The offline cost table and the live call measurements cover different payloads. Do not add up the offline rows to infer the live prompt length.

The checker can reconstruct packing, answer keys, support, call reuse and arithmetic from the supplied fields. It relies on the recorded costs, allowed histories, normalized responses and shown IDs. It cannot independently reconstruct the full event streams, retokenize original prompts, authenticate model execution, verify exact checkpoints or audit provider metering. No private prompts, raw model text or runtime receipts are included.
