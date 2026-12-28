"""Constrained temporal-difference learning over metered team graphs."""

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import asdict, dataclass

from .budget import BudgetedScheduler, BudgetError
from .core import _number
from .ope import LoggedAction


def cvar(losses, alpha=0.90):
    """Upper-tail empirical expected shortfall, including fractional boundary mass."""
    _number(alpha, "alpha")
    ordered = list(losses)
    if not ordered or alpha >= 1:
        raise ValueError("need losses and alpha below one")
    for value in ordered:
        _number(value, "loss")
    ordered.sort(reverse=True)
    mass = (1 - alpha) * len(ordered)
    k = int(mass)
    return (
        math.fsum(ordered[:k]) + (mass - k) * ordered[k]
        if k < len(ordered)
        else math.fsum(ordered)
    ) / mass


def failure_probability(errors, observations, threshold=0.15):
    """P(error rate > threshold) under a Beta(1, 9) prior via a binomial CDF."""
    _number(errors, "errors", integer=True)
    _number(observations, "observations", integer=True)
    _number(threshold, "threshold")
    if errors > observations or observations > 256 or threshold > 1:
        raise ValueError("invalid posterior parameters")
    n = 9 + observations
    return min(
        1.0,
        math.fsum(
            math.comb(n, k) * threshold**k * (1 - threshold) ** (n - k)
            for k in range(errors + 1)
        ),
    )


class Acquisition:
    """Reserve before drawing an action. Only one unsettled observation at a time."""

    def __init__(self, bounds, *, total, share):
        _number(total, "total", minimum=1)
        _number(share, "acquisition share")
        if not bounds or share > 1:
            raise ValueError("invalid history allowance")
        self._bounds = dict(bounds)
        for value in self._bounds.values():
            _number(value, "bound")
        self.limit = total * share
        self.spent = 0
        self._pending = False
        self._rows = []

    @property
    def log(self):
        if self._pending:
            raise BudgetError("unsettled history request")
        return tuple(self._rows)

    def reserve(self):
        if self._pending:
            raise BudgetError("unsettled history request")
        self._pending = self.spent + max(self._bounds.values()) <= self.limit
        return self._pending

    def settle(self, row):
        if not self._pending:
            raise BudgetError("reserve before collection")
        if (
            not isinstance(row, LoggedAction)
            or set(row.probabilities) != set(self._bounds)
            or min(row.probabilities.values()) <= 0
            or row.cost > self._bounds[row.action]
        ):
            raise BudgetError("incompatible history or exceeded bound")
        self.spent += row.cost
        self._rows.append(row)
        self._pending = False


@dataclass(frozen=True, slots=True)
class RiskPolicy:
    tail_ms: float = 200
    alpha: float = 0.90
    window: int = 16
    error_limit: float = 0.15
    alarm: float = 0.45
    rate: float = 0.35
    gamma: float = 0.7
    blend: float = 0.35
    adaptive: bool = True
    bayesian: bool = True
    tail: bool = True

    def __post_init__(self):
        _number(self.window, "window", integer=True, minimum=1)
        _number(self.tail_ms, "tail limit", minimum=1e-9)
        if self.window > 256:
            raise ValueError("window must be at most 256")
        for k in ("alpha", "error_limit", "alarm", "rate", "gamma", "blend"):
            v = getattr(self, k)
            _number(v, k)
            if v > 1 or (k in ("alpha", "gamma") and v == 1):
                raise ValueError("invalid risk parameter")
        if any(type(v) is not bool for v in (self.adaptive, self.bayesian, self.tail)):
            raise ValueError("expected boolean controls")


class RiskScheduler(BudgetedScheduler):
    """One stream. Target includes the assigned historical acquisition charge."""

    def __init__(
        self, profiles, *, target, horizon, history_cost=0, risk=RiskPolicy(), **kwargs
    ):
        _number(target, "gross target", minimum=1)
        _number(horizon, "horizon", integer=True, minimum=1)
        _number(history_cost, "history cost")
        if not isinstance(risk, RiskPolicy):
            raise ValueError("expected RiskPolicy")
        net = math.floor((target * horizon - history_cost) / horizon)
        super().__init__(profiles, target=net, horizon=horizon, **kwargs)
        self.risk = risk
        self.history_cost = history_cost
        self.gross = target * horizon
        self._signature = hashlib.sha256(
            json.dumps([self._signature, asdict(risk), self.gross, history_cost]).encode()
        ).hexdigest()
        self._observations = {}
        self._q = {}
        self._pending_td = None
        self._squares = 0.0

    def _next_price(self, gradient):
        if not self.risk.adaptive:
            return super()._next_price(gradient)
        self._squares += gradient**2
        return max(0.0, self.price + self.step_size * gradient / math.sqrt(1 + self._squares))

    def _learn(self, future):
        if self._pending_td is None:
            return
        key, action, reward = self._pending_td
        values = self._q.setdefault(key, [None] * len(self.profiles))
        previous = values[action] or 0.0
        values[action] = previous + self.risk.rate * (
            reward + self.risk.gamma * future - previous
        )
        self._pending_td = None

    def _rank(self, bucket, state, eligible, estimates, target):
        allowed, estimates, extra = super()._rank(bucket, state, eligible, estimates, target)
        cfg = self.risk
        recent = self._observations.get(target, [])
        warnings = []
        blocked = []
        stats = {}
        for i, p in enumerate(self.profiles):
            samples = [(y, t) for a, y, t in recent if a == i]
            probability = failure_probability(
                sum(y for y, _ in samples), len(samples), cfg.error_limit
            )
            loss = cvar([t for _, t in samples], cfg.alpha) if samples else None
            unsafe = cfg.bayesian and probability > cfg.alarm
            slow = cfg.tail and loss is not None and loss > cfg.tail_ms
            stats[p.name] = dict(n=len(samples), posterior=probability, cvar=loss)
            if unsafe or slow:
                warnings.append(p.name)
                if i and i in allowed:
                    allowed.remove(i)
                    blocked.append(p.name)
        slack = self.remaining / (self.horizon - self.completed) / self.target
        band = "low" if slack < 0.95 else "high" if slack > 1.05 else "even"
        key = target + "." + band
        values = self._q.get(key, [None] * len(self.profiles))
        # Bootstrap from the next observed state, never a future simulated outcome.
        next_arms = (
            [0] if not state["round"] or (self.guardrails and state["rollback"]) else allowed
        )
        self._learn(max(values[i] or 0.0 for i in next_arms))
        values = self._q.get(key, [None] * len(self.profiles))
        scores = []
        for i, (n, mean, point, transfer) in enumerate(estimates):
            if values[i] is not None:
                mean = (1 - cfg.blend) * mean + cfg.blend * (values[i] + 0.5 - self.price)
            scores.append((n, mean, point, transfer))
        extra["risk"] = dict(
            band=band,
            stats=stats,
            alerts=warnings,
            blocked=blocked,
            history=self.history_cost,
            gross=self.gross,
            tail_ms=cfg.tail_ms,
            alpha=cfg.alpha,
            adaptive=cfg.adaptive,
        )
        return allowed, scores, extra

    def _update(self, decision, index, metrics):
        target = decision[0]
        details = super()._update(decision, index, metrics)
        risk = details["decision"].pop("risk")
        details["risk"] = risk
        recent = self._observations.setdefault(target, [])
        recent.append([index, metrics["status"] != "ok", metrics["wall_ms"]])
        del recent[: -self.risk.window]
        gradient = metrics["cost"] / self.target - 1
        price = details["budget"]["price"]
        if self.risk.blend:
            self._pending_td = [
                target + "." + risk["band"],
                index,
                metrics["reward"] - 0.5 - price * gradient,
            ]
            if self.completed == self.horizon:
                self._learn(0.0)
        risk.update(
            all_in=self.spent + self.history_cost,
            step=self.step_size / math.sqrt(1 + self._squares),
        )
        return details

    def snapshot(self):
        return dict(
            version=4,
            ledger=super().snapshot(),
            observations=deepcopy(self._observations),
            q=deepcopy(self._q),
            pending=deepcopy(self._pending_td),
            squares=self._squares,
        )

    def restore(self, data):
        if self.completed or self._running or self._locked:
            raise BudgetError("only restore into a fresh ledger")
        try:
            if data["version"] != 4:
                raise ValueError("expected risk snapshot")
            squares = data["squares"]
            _number(squares, "dual accumulator")
            obs, q, pending = deepcopy((data["observations"], data["q"], data["pending"]))
            contexts = data["ledger"]["learner"]["contexts"]
            if obs.keys() != contexts.keys():
                raise ValueError("inconsistent evidence")

            def action(i):
                _number(i, "profile", integer=True)
                if i >= len(self.profiles):
                    raise ValueError("invalid profile")

            def state(k):
                context, band = k.rsplit(".", 1)
                if context not in contexts or band not in ("low", "high", "even"):
                    raise ValueError("invalid TD state")

            for key, rows in obs.items():
                if type(rows) is not list or len(rows) != min(
                    contexts[key]["round"], self.risk.window
                ):
                    raise ValueError("invalid observation count")
                for i, y, t in rows:
                    action(i)
                    if type(y) is not bool:
                        raise ValueError("invalid outcome")
                    _number(t, "latency")
            for k, values in q.items():
                state(k)
                if type(values) is not list or len(values) != len(self.profiles):
                    raise ValueError("invalid Q values")
                for v in values:
                    if v is not None:
                        _number(v, "Q", minimum=-math.inf)
            need = bool(self.risk.blend and 0 < data["ledger"]["completed"] < self.horizon)
            if need != (pending is not None):
                raise ValueError("invalid TD transition")
            if need:
                k, i, r = pending
                state(k)
                action(i)
                _number(r, "TD reward", minimum=-math.inf)
            super().restore(data["ledger"])
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("invalid risk snapshot") from exc
        self._observations, self._q, self._pending_td, self._squares = obs, q, pending, squares
