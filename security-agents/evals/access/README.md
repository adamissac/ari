# Ask about a repair offline

From the repository root, run with Python 3.12. The default runs without model downloads, credentials, or a network connection.

```sh
export PYTHONPATH="$PWD/security-agents"
D=security-agents/evals/access
python "$D/ask.py" "$D/proof.json" --question "Can a guest edit notes?"
python "$D/baseline.py"
```

The input is a saved worker proof or a JSON object containing it under `proof`. The fixture was produced with real PostgreSQL from the synthetic notes table. To repeat that experiment in an isolated development environment with pgserver 0.1.4 and psycopg 3.3.6 installed, run `python "$D/rehearse.py" > /tmp/proof.json`. The rehearsal accepts no repository or database arguments and runs only its bundled SQL.

The reader displays six measurements for a visitor and a signed-in tester. An update count comes from a no-op update against a seeded row. No claim about deployment, deletion, insertion, production access, or unrelated rows follows. The reader trusts local proof provenance. It cannot verify that a supplied JSON file is genuine. Only the existing proof worker can decide whether to open a PR. Missing or malformed measurements are omitted. An incomplete snapshot, reported problem or conflicting access result suppresses the pass label. History requires two verified snapshots. Write-only fixes can preserve shared reads.

For project history, save two local worker records with matching nonempty `project_id`, `repo_id`, `finding_key` and nested `proof`. Run `python "$D/ask.py" newer.json --previous older.json`. Before and after in this view refer to the older and newer post-repair experiments. You supply the order. No customer content is persisted or used for training by these scripts.

## Model selection

The 998 English training questions are generated from templates in questions.py. The 28 separate handwritten examples cover six access questions and an unsupported class. This is a small development benchmark with shared vocabulary, unsuitable for estimating real-world accuracy. More independent evaluation is needed before automatic routing.

| Router | Top choice correct | Suggested a row | Wrong suggestions |
|---|---:|---:|---:|
| Nearest question | 28/28 | 20 | 0 |
| Two-layer BERT | 25/28 | 23 | 2 |
| Four-layer BERT | 24/28 | 25 | 3 |

The first column includes unsupported questions before abstention. Nearest question uses Jaccard word overlap, requires 0.35 and abstains when tied across labels. The optional neural models use a 0.90 softmax cutoff. These scores are uncalibrated. The reader always displays all comparable measurements, including after a failed model load. Use reviewed, explicitly permissioned examples for future extensions. There is no automatic ingestion from assessments.

## Reproduce fine-tuning

Use a separate environment with torch 2.6.0, transformers 4.57.6 and numpy 2.2.6. Choose a CPU wheel or a CUDA wheel for your device. The trainer uses one visible CUDA device when available. The measured runs used two CPU threads, ten epochs and seed 42. Keep model weights outside git.

```sh
mkdir -p /tmp/ari-base
for f in config.json vocab.txt model.safetensors; do
  curl -fsSL "https://huggingface.co/google/bert_uncased_L-2_H-128_A-2/resolve/30b0a37ccaaa32f332884b96992754e246e48c5f/$f" -o "/tmp/ari-base/$f"
done
python "$D/train.py" /tmp/ari-base /tmp/ari-tuned
python "$D/ask.py" "$D/proof.json" --model /tmp/ari-tuned --question "Can I edit another user's notes?"
```

The comparison used google/bert_uncased_L-4_H-128_A-2 at c29bee83fc7f003ac8c5e6e135529da4ecddb7c3 with its original weights converted to safetensors using torch.load with weights_only=True. Both are modified Google BERT Miniatures (Apache 2.0). Training changes encoder weights and adds a seven-way classifier. The training data SHA-256 is recorded in each report. The CLI reads local safetensors only. No paid infrastructure is required.
