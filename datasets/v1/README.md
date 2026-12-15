# Steel Onslaught · 5v5 research datasets · v1

Three questions use two sets of game records. The first two concern recall. The third counts wins in scripted endgames. Both sets are independent of the three 2v2 demonstration replays and the later full-match Qwen studies.

| ID | Question and observation | Data and method |
|---|---|---|
| SO-01 | If the right turn ID is supplied, does the evidence fit? At 4,096 tokens, 394 of 4,282 probes fit with full records, 1,437 with compact records and all 4,282 with either lookup. | [Packing rules and costs](ledger/README.md#reachability-with-the-correct-turn-id-supplied) · [150 histories](ledger/positions.csv) · [170 turn costs](ledger/turn-costs.csv) · [Checker](ledger/check_ledger.py) |
| SO-02 | Can a model locate and support its answer? At 131,072, full history supported 8/9 and tagged lookup 9/9. Counting both calls reduced total input by 13.4% across serving labels, while Luna alone used 26.1% more. | [Questions and scoring](ledger/README.md#live-recall-and-scoring) · [53 turns](ledger/turns.json) · [Selections, visible IDs and answers](ledger/questions.json) · [24 calls](ledger/calls.csv) · [Checker](ledger/check_ledger.py) |
| SO-03 | Did matching the scoring rule change a scripted goalie's results? There were 141 wins without history, 163 pooling rules and 174 filtering by team and rule. The graph and table had to return the same records. | [Rules and results](scripted/README.md) · [Practice](scripted/practice.csv) · [384 decisions](scripted/decisions.csv) · [Starting states](scripted/openings.csv) · [396 endings](scripted/branches.jsonl) · [Checker](scripted/check_game.py) |

## Check a local copy

Download this directory with subfolders intact. Read the scripts and run the following here with uv and Python 3.12 or newer already installed.

```sh
uv run --offline --no-project --no-cache python -I -B verify.py
```

The [runner](verify.py) checks [SHA-256 hashes](SHA256SUMS) before running both standard-library checkers. Compare the results with [expected output](expected.txt). A hash check establishes agreement with the supplied copy. It cannot authenticate the collection process. Exact prompts, service receipts and provider identifiers are excluded. All inputs are sanitized, first-party study exports. Model names represent serving labels. OpenAI Codex assisted the analysis and tooling.

## Reading the numbers

- SO-01 measures reachability with the correct address supplied. The checker takes the recorded costs as inputs. In SO-02 the model chose the evidence. A correct guess with incomplete support earned no credit. Tagged and movement lookups each used one selection call and one answer call per model. Those same call pairs appear under both budgets. They count once in the distinct-call total.
- SO-03 starts on turn 38. In Contested, taking an undefended enemy base scores points. In Survival, bases score nothing and the higher combined health on turn 40 wins. Either team can win early by eliminating the other. These are paired decisions on 96 evaluation maps. The practice export includes only the 73 positions with eligible alternatives. These data can establish a difference from filtering by rule. They cannot establish an advantage of storing the records in a graph.
- [The original study description](https://github.com/jonahgabriel/steel_onslaught/blob/17995f543e9ffaabab33b49129974442a9212bab/examples/five-arena/context/README.md#L13-L69) distinguishes the code from the archived inputs. It covers additional calls outside this release. The recall subset here includes two budgets and three questions about a single briefing. The [original context implementation](https://github.com/jonahgabriel/steel_onslaught/tree/963da02b66612d014d12a094fe2394be82a3bf3e/examples/five-arena) provides method context only.

Cite the dataset ID, version and full commit of this directory. A changed dataset or scoring policy should receive a new version. The [machine-readable index](index.json) lists each study and its files.

## Licenses

The [study data](LICENSE-DATA.md) is CC BY 4.0. The Python checkers, including `verify.py`, are [MIT-licensed](LICENSE-MIT.txt).
