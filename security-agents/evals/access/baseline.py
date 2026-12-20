"""Nearest synthetic question by word overlap. Abstain on weak or conflicting matches."""

import re
from functools import cache

from questions import LABELS, TEST, training


def words(question: str) -> set[str]:
    return set(re.findall("[a-z]+", question.lower()))


@cache
def examples() -> list[tuple[set[str], int]]:
    return [(words(q), label) for q, label in training()]


def nearest(question: str) -> tuple[int, float, bool]:
    tokens = words(question)
    scores = [len(tokens & x) / len(tokens | x) for x, _ in examples()]
    score = max(scores)
    best = examples()[scores.index(score)][1]
    conflict = any(label != best and s == score for s, (_, label) in zip(scores, examples(), strict=True))
    return best, score, conflict


def suggest(question: str) -> str:
    if len(question) > 512:
        return "unknown"
    index, score, conflict = nearest(question)
    return LABELS[index] if score >= 0.35 and not conflict else "unknown"


def benchmark() -> dict[str, int]:
    correct = total = answered = wrong = 0
    for label, group in enumerate(TEST):
        for q in group:
            correct += nearest(q)[0] == label
            total += 1
            suggestion = suggest(q)
            if suggestion != "unknown":
                answered += 1
                wrong += suggestion != LABELS[label]
    return {"correct": correct, "total": total, "answered": answered, "wrong_answers": wrong}


if __name__ == "__main__":
    print(benchmark())
