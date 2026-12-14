# Ledger memory trial

The pilot asks whether a captain can use a tagged index or a focused view of its own
event history in a smaller briefing. The default test suite uses synthetic turns
and scripted orders. It needs no external service, tokenizer download or private data.

```sh
PYTHONPATH=examples/five-arena uv run --frozen pytest -q examples/five-arena/context
```

## What was measured

The original archive held six completed games and four partial games. We checked the
170 captain orders against their ONEX receipts and replayed each simultaneous turn.
Every history stops before the decision under test. A team gets its own previous turns
and only completed games from earlier batches with a different squad seed.

- **Coverage** asks a known-address question about a friendly starting position.
  Of 4,282 questions, the 4K budget covered 394 with full records, 1,437 with
  compact records and all 4,282 with either lookup method. A perfect lookup
  measures reachability. Longer histories supply more questions.
- **Recall** asks for the first blocked move in each of three games, including
  every affected unit and starting square. All three models used the same briefing.
  Answers require an unbroken prefix through the stop or a complete index with
  retrieved evidence. A partial history may warrant an abstention.
- **Decisions** compare four original positions with the opponent's simultaneous
  order held fixed, then use a shared scripted policy if play continues. Three are
  consecutive positions in one game. With a tagged index, Luna chose the same
  order as the no-history baseline in all four. The adaptive variant also
  offered cross-turn views. In the one case where Luna changed its order, it
  fetched a single earlier turn instead. No variant changed the winner.

| Briefing | Evidence-backed answers per model at 2K | Game input tokens for complete history |
| --- | --- | --- |
| Full team records | 0 of 3 | 39,255 |
| Compact team records | 1 of 3 | 9,958 |
| Index then selected records | 3 of 3 | 1,560 across two calls |
| Selected movement view | 3 of 3 | 822 across two calls |

The last column compares input when the entire history is available. At 2K, older
records fell outside the first two briefings. The movement view is a purpose-built
projection. Selecting and fetching it incurs a second call. Across these models
total measured input sometimes **increased** with the index due to harness overhead.
These three linked questions cannot establish a general model ranking or a win rate.

The 65 distinct calls used a local delegation harness. Event publication to the
deployed queue was unconfirmed. Each budget limits the game portion per call, using
the Qwen3 tokenizer and reserving 240 tokens for output. Hardware context limits
were unchanged. Identical prompts within a treatment reuse the original receipt
across budgets. This archive fits in both 128K and 1M.

## Rebuild the original study locally

This is a fixed study of the seeds and positions in `config.json`. It requires the
operator's archived data, which stays outside Git. Keep the following three directories
separate, including when serving the viewer on loopback.

| Variable | Local inputs |
| --- | --- |
| `STEEL_ARCH` | Original five, terrain/scatter18 and wide64/cup trial folders, each with private order receipts |
| `STEEL_SITE` | five, scatter and wide64 replay directories containing results.json and index.html |
| `STEEL_MEMORY_DIR` | Study-specific tokenizer.json and live/ tree with local delegation receipts and saved outcomes |

The default study directory is `.onex_state/ledger-memory`. Use the tokenizer
from Qwen/Qwen3-8B matching the SHA-256 in the config. The report verifies
input hashes, model, measured usage, answer, turn outcomes and call identity.
It rebuilds the projection matrix and score from source receipts before writing
`context/index.html` and `context/results.json` under the replay site.
The site includes derived game evidence. Keep it local.

Use the original 5v5 pilot for this archive. The current Mobile Keeper default
changes the remaining hull after one of the four positions. The orders under
test and winners stay the same, but the verifier checks the entire result.
From the repository root, extract the 5v5 files from the study revision into a
temporary directory. Your checkout and its default pilot stay unchanged.

```sh
snapshot=$(mktemp -d)
git archive 963da02b66612d014d12a094fe2394be82a3bf3e examples/five-arena | tar -x -C "$snapshot"
export PYTHONPATH="$snapshot/examples/five-arena"
study="$PYTHONPATH/context"
uv run --frozen --with tokenizers==0.22.2 python -m pytest -q "$study/check_archive.py"
uv run --frozen --with tokenizers==0.22.2 python "$study/report.py" "$STEEL_ARCH" "$STEEL_SITE"
```

With that site served locally, run `check_report.py` with the full report URL.
The browser checks target the recorded baseline. To measure coverage alone,
run `matrix.py` with the same archive and site arguments.
It writes private chain, scope and coverage files in the study directory.

## Optional resampling

Use a fresh study directory with the pinned tokenizer. Keep the original archive
fixed. Set `STEEL_DELEGATE_SCRIPT` to the local harness delegation script.
Only `--live` dispatches outside the process. Those calls send game observations
to the configured models and use the signed-in account's quota. Missing receipts
in offline mode fail closed. Use one process per study directory.

```sh
uv run --frozen --with tokenizers==0.22.2 python "$study/run_choice.py" "$STEEL_ARCH" "$STEEL_SITE" --live
uv run --frozen --with tokenizers==0.22.2 python "$study/recall.py" "$STEEL_ARCH" "$STEEL_SITE" --models luna --live
uv run --frozen --with tokenizers==0.22.2 python "$study/recall.py" "$STEEL_ARCH" "$STEEL_SITE" --models terra astra --windows 2048 32768 131072 --live
```

The report's recall scores exclude unsupported answers even if the recorded coordinates
happen to match. The raw count in each model record measures literal matches only.
