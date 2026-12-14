# Squad lab examples

Run these commands from the repository root. Each YAML file describes one experiment. Corpus paths in a manifest are relative to that file.

## Run an offline comparison

```sh
uv run --frozen so squad-lab run examples/squad-lab/offline \
  --output-dir runs/squad-offline --jobs 4
```

The directory produces eight matches. Each setup has a control and a treatment, and the receiving pilot plays each side. Both pilots are deterministic scripts. The control receives zero historical context.

| Manifest | Evaluation | Treatment |
| --- | --- | --- |
| `offline/standard.yaml` | 20 × 20, standard stats | A fixed excerpt from the scripted practice match, up to 4,096 bytes |
| `offline/guilds.yaml` | 40 × 40, Red Courier +2 and Blue Foundry +1 | A briefing drawn from the same corpus with a 4,096-byte allowance |

Open `runs/squad-offline/analysis.json` for paired results, `report.json` in the same directory for the run index and `cases/` for the individual recordings. Each pair has the same receiving seat and repeat. A win earns one result point, a draw earns half a point and a loss earns zero. Compare the control and treatment **within** each manifest. These runs exercise the plumbing for supplying evidence. The scripted pilots follow their built-in policy in both arms.

Open any completed case in the [replay explorer](../replay-explorer/README.md) to follow its orders, referee events and planning receipts on the board.

### Rebuild the teaching corpus

The bundled corpus comes from the Red scripted pilot on a rotated 24 × 24 practice board. Both teams scored in rounds seven, eight and nine, reaching three points together. A case ID includes the rule and pilot implementation fingerprints. Updating that code can give the same sequence of orders a new case ID and corpus digest. To rebuild it into a separate file, run the teacher and extract the Red pilot’s recorded game.

```sh
uv run --frozen so squad-lab run examples/squad-lab/teachers/scripted.yaml \
  --output-dir runs/scripted-practice
uv run --frozen so squad-lab corpus \
  --source runs/scripted-practice/cases/*.json --seat red --group-id scripted-practice-24 \
  --output runs/scripted-practice.json
```

## Compare Astra and Luna as sources

The following commands make live calls using a signed-in Codex installation with access to `gpt-6.2-astra` and `gpt-6-luna`. They generate two independent practice games on the same 24 × 24 board against the same scripted opponent. Each teacher plays Red. Use a fresh directory for the example so its corpus paths are writable.

```sh
(
set -e
mkdir -p runs
cp -R examples/squad-lab runs/luna-study
for teacher in astra luna; do
  uv run --frozen so squad-lab run "runs/luna-study/teachers/$teacher.yaml" \
    --output-dir "runs/luna-study/$teacher-practice"
  uv run --frozen so squad-lab corpus \
    --source "runs/luna-study/$teacher-practice"/cases/*.json \
    --seat red --group-id "$teacher-practice-24" \
    --output "runs/luna-study/corpora/$teacher-practice.json"
done
uv run --frozen so squad-lab run runs/luna-study/luna-transfer/evaluate.yaml \
  --output-dir runs/luna-evaluation --jobs 2 --model-jobs 2
)
```

On the held-out 40 × 40 board, Luna receives either zero history, Astra's corpus or Luna's corpus. All three arms face the same scripted opponent and play both seats. Each treatment has the same 4,096-byte budget. Use a new study directory when changing a source manifest or replacing a corpus.

### Use a local model

To use a local OpenAI-compatible server in a copy of a manifest, set the pilot's `kind` to `local`. Put the exact model ID that server returns in `model`. The following receiver reads its full chat-completions URL from `SQUAD_MODEL_URL`.

```yaml
receiver:
  kind: local
  model: your-served-model-id
  endpoint_env: SQUAD_MODEL_URL
```

For a local server listening on port 8000, export `SQUAD_MODEL_URL=http://127.0.0.1:8000/v1/chat/completions` in the shell running the experiment. The opponent can keep its original configuration.

The local adapter sends an unauthenticated chat-completions request. A completed response must identify the configured `model`, set `choices[0].finish_reason` to `stop` and return a JSON object encoded as text in `choices[0].message.content`. The model chooses from the legal orders supplied with each request. For the signed-in Codex adapter, the recognized IDs are Luna (`gpt-6-luna`), Terra (`gpt-6.1-terra`) and Astra (`gpt-6.2-astra`).

The [local head-to-head examples](local) play Qwen against Luna and Terra from both seats. Set `STEEL_LOCAL_ENDPOINT` to the full chat-completions URL of the server hosting the named Qwen model. Run one game at a time when the games share one local inference slot.

```sh
uv run --frozen so squad-lab run examples/squad-lab/local \
  --output-dir runs/local-head-to-head --jobs 1 --model-jobs 1
```

These manifests set `generation.enable_thinking: false` for Qwen. A compatible server receives this setting as `chat_template_kwargs.enable_thinking`. Omitting it uses the server's template default. Both settings use the same 4,096-token output limit. A reply that exhausts that limit without a final order is recorded as a failed case.

## Test a tactical prompt

This example plays eight live Luna matches against the same scripted opponent on the 40 × 40 Freight Exchange board. Each side fields one brawler and one sniper with Courier +1. Luna plays twice in each seat with its usual instructions and twice in each seat with an added instruction to advance the brawler under cover. Both arms receive zero game history.

```sh
uv run --frozen so squad-lab run examples/squad-lab/tactics/advance-under-cover.yaml \
  --output-dir runs/luna-cover --jobs 8 --model-jobs 8
```

Edit `strategy_prompt` in the treatment arm to test different wording. The receiving pilot sees it on each planning turn.

In `runs/luna-cover/analysis.json`, each arm in `strata[].arms[]` reports wins, draws, losses and a `brawler_cover` summary. Its `measured_games` counts games with exactly one receiving brawler and one opposing sniper. An `advance` moves the brawler closer to the nearest cell of the enemy relay, measured by Manhattan distance. Both tanks must have been alive at the start of that round. Divide `wall_blocked` by `advances` to see how often a wall broke the sightline between their actual positions after movement. Divide `in_range_wall_blocked` by `in_range` for advances that ended within the sniper’s weapon band. A zero denominator means there were no qualifying advances.
