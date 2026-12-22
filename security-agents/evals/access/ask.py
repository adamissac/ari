"""Read a local repair proof. Optional inference is offline and only reorders evidence."""

import argparse
import json
from pathlib import Path

from baseline import suggest
from questions import LABELS

from security_agents.checks.access_answers import compare, explain


def predict(directory: Path, question: str) -> str:
    import torch
    from transformers import BertForSequenceClassification, BertTokenizerFast

    torch.set_num_threads(2)
    tokenizer = BertTokenizerFast.from_pretrained(directory, local_files_only=True)
    model = BertForSequenceClassification.from_pretrained(
        directory, local_files_only=True, use_safetensors=True
    )
    if model.config.id2label != dict(enumerate(LABELS)):
        raise ValueError("Incompatible checkpoint")
    tokens = tokenizer(question, return_tensors="pt")
    if tokens.input_ids.shape[1] > 64:
        return "unknown"
    with torch.inference_mode():
        score, index = model.eval()(**tokens).logits.softmax(-1).max(-1)
    return LABELS[int(index)] if float(score) >= 0.9 else "unknown"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("proof", type=Path)
    p.add_argument("--model", type=Path)
    p.add_argument("--question")
    p.add_argument("--previous", type=Path)
    args = p.parse_args()
    row = json.loads(args.proof.read_text())
    proof = row.get("proof", row) if isinstance(row, dict) else None
    if args.previous:
        previous = json.loads(args.previous.read_text())
        if not isinstance(previous, dict) or not isinstance(row, dict):
            p.error("Expected two repair records")
        try:
            print(compare(previous, row))
        except ValueError as exc:
            p.error(str(exc))
        return
    focus = None
    if args.question:
        focus = suggest(args.question)
        if args.model and args.model.is_dir() and len(args.question) <= 512:
            try:
                focus = predict(args.model, args.question)
            except Exception:
                # The optional ML stack may be missing or the checkpoint incomplete.
                focus = "unknown"
    print(explain(proof if isinstance(proof, dict) else {}, focus))


if __name__ == "__main__":
    main()
