"""Fine-tune a small local encoder with a frozen held-out question set."""

import argparse
import hashlib
import json
from pathlib import Path

import torch
from questions import LABELS, TEST, training
from transformers import BertForSequenceClassification, BertTokenizerFast


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False)
    torch.set_num_threads(2)
    torch.manual_seed(42)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    tok = BertTokenizerFast.from_pretrained(args.base, local_files_only=True)
    model = BertForSequenceClassification.from_pretrained(
        args.base,
        local_files_only=True,
        use_safetensors=True,
        num_labels=len(LABELS),
        id2label=dict(enumerate(LABELS)),
        label2id={v: k for k, v in enumerate(LABELS)},
    ).to(device)
    rows = list(training())
    tests = [(q, i) for i, group in enumerate(TEST) for q in group]
    assert not {q.lower().strip("?") for q, _ in tests} & {q.lower() for q, _ in rows}
    train = tok([q for q, _ in rows], padding=True, return_tensors="pt").to(device)
    y = torch.tensor([i for _, i in rows], device=device)
    held = tok([q for q, _ in tests], padding=True, return_tensors="pt").to(device)
    gold = torch.tensor([i for _, i in tests], device=device)

    @torch.no_grad()
    def evaluate():
        model.eval()
        scores, pred = model(**held).logits.softmax(-1).max(-1)
        accepted = (scores >= 0.9) & (pred != 6)
        return {
            "correct": int((pred == gold).sum()),
            "answered": int(accepted.sum()),
            "wrong_answers": int((accepted & (pred != gold)).sum()),
            "total": len(tests),
        }

    report = {
        "device": device,
        "train_count": len(rows),
        "data_sha256": hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
        "untrained_head": evaluate(),
    }
    optim = torch.optim.AdamW(model.parameters(), lr=0.0004)
    model.train()
    for _ in range(10):
        for batch in torch.randperm(len(rows), device=device).split(32):
            optim.zero_grad()
            loss = model(**{k: v[batch] for k, v in train.items()}, labels=y[batch]).loss
            loss.backward()
            optim.step()
    report["tuned"] = evaluate()
    print(report)
    model.save_pretrained(args.output, safe_serialization=True)
    tok.save_pretrained(args.output)
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
