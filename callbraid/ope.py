"""Evaluate fixed deterministic bucket policies on randomized bandit logs."""

import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .core import _label, _number


@dataclass(frozen=True, slots=True)
class LoggedAction:
    bucket: str
    action: str
    probabilities: Mapping[str, float]
    reward: float
    cost: float

    def __post_init__(self):
        _label(self.bucket)
        _label(self.action)
        _number(self.reward, "reward", minimum=-1)
        _number(self.cost, "cost")
        probs = dict(self.probabilities)
        for action, p in probs.items():
            _label(action)
            _number(p, "probability")
            if p > 1:
                raise ValueError("invalid probability")
        if (
            self.reward > 1
            or not probs.get(self.action)
            or not math.isclose(math.fsum(probs.values()), 1, abs_tol=1e-10)
        ):
            raise ValueError("invalid reward or logging distribution")
        object.__setattr__(self, "probabilities", MappingProxyType(probs))


@dataclass(frozen=True, slots=True)
class Estimate:
    ips: float
    snips: float
    dr: float


@dataclass(frozen=True, slots=True)
class Evaluation:
    samples: int
    matches: int
    ess: float
    max_weight: float
    reward: Estimate
    cost: Estimate


def evaluate(log, policy):
    """Two-fold cross-fit with alternate rows per bucket. No weight clipping."""
    counts = defaultdict(int)
    sums = defaultdict(lambda: [0, 0.0, 0.0])
    rows = []
    for row in log:
        if not isinstance(row, LoggedAction) or row.bucket not in policy:
            raise ValueError("expected LoggedAction and a policy covering every bucket")
        target = policy[row.bucket]
        p = row.probabilities.get(target, 0)
        if not p:
            raise ValueError("no logging support for target")
        fold = counts[row.bucket] % 2
        counts[row.bucket] += 1
        weight = 1 / p if target == row.action else 0
        _number(weight * weight, "squared weight")
        if weight:
            d = sums[row.bucket, fold]
            d[0] += 1
            d[1] += row.reward
            d[2] += row.cost
        rows.append((row, fold, weight))
    if not rows or any(not (sums[b, 0][0] + sums[b, 1][0]) for b in counts):
        raise ValueError("need matching outcomes in each bucket")
    total = math.fsum(w for _, _, w in rows)
    squares = math.fsum(w * w for _, _, w in rows)

    def estimate(field, index):
        ips = dr = 0.0
        for row, fold, w in rows:
            stats = sums[row.bucket, 1 - fold]
            prediction = stats[index] / max(1, stats[0])
            y = getattr(row, field)
            ips += w * y
            dr += prediction + w * (y - prediction)
        return Estimate(ips / len(rows), ips / total, dr / len(rows))

    return Evaluation(
        len(rows),
        sum(w > 0 for _, _, w in rows),
        total**2 / squares,
        max(w for _, _, w in rows),
        estimate("reward", 1),
        estimate("cost", 2),
    )
