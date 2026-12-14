"""Score-proportional weights with a per-name cap and a cash reserve."""

from __future__ import annotations


def score_weights(scores: dict[str, float], top_n: int = 5, invest: float = 0.8, cap: float = 0.2) -> dict[str, float]:
    """Spread ``invest`` of the book over the ``top_n`` best scores.

    Weights are proportional to score; any name over ``cap`` is pinned at the
    cap and the excess is re-spread over the rest. If every name hits the cap
    the leftover stays in cash, so the total can be below ``invest``.
    """
    ranked = sorted(((t, s) for t, s in scores.items() if s > 0), key=lambda x: (-x[1], x[0]))[:top_n]
    if not ranked:
        return {}
    weights: dict[str, float] = {}
    free = dict(ranked)
    budget = invest
    while free:
        total = sum(free.values())
        trial = {t: budget * s / total for t, s in free.items()}
        over = [t for t, w in trial.items() if w > cap]
        if not over:
            weights.update(trial)
            break
        for t in over:
            weights[t] = cap
            budget -= cap
            del free[t]
        if budget <= 0:
            break
    return weights
