from __future__ import annotations

from typing import Sequence


def accuracy(gold: Sequence[bool], pred: Sequence[bool]) -> float:
    if not gold:
        return 0.0
    hits = sum(int(g == p) for g, p in zip(gold, pred, strict=True))
    return round(hits / len(gold), 4)


def cohen_kappa(gold: Sequence[bool], pred: Sequence[bool]) -> float:
    n = len(gold)
    if n == 0:
        return 0.0
    agree = sum(int(g == p) for g, p in zip(gold, pred, strict=True)) / n
    p_gold = sum(gold) / n
    p_pred = sum(pred) / n
    expected = p_gold * p_pred + (1 - p_gold) * (1 - p_pred)
    if expected >= 1.0:
        return 1.0
    return round((agree - expected) / (1 - expected), 4)


def confusion(gold: Sequence[bool], pred: Sequence[bool]) -> dict[str, int]:
    tp = fp = tn = fn = 0
    for g, p in zip(gold, pred, strict=True):
        if g and p:
            tp += 1
        elif not g and p:
            fp += 1
        elif not g and not p:
            tn += 1
        else:
            fn += 1
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn}
