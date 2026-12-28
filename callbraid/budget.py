"""Stream-wide finite-horizon budget with a projected price and offline priors."""

import hashlib
import json
from collections import defaultdict
from dataclasses import asdict

from .contextual import ContextualScheduler
from .core import _number
from .ope import LoggedAction, evaluate


class BudgetError(RuntimeError):
    """No more dispatches are allowed on this ledger."""


class BudgetedScheduler(ContextualScheduler):
    """Share one ledger across all contexts. Profile zero must be affordable."""

    def __init__(
        self,
        profiles,
        *,
        target,
        horizon,
        bounds,
        log=(),
        step_size=0.12,
        prior_mass=2,
        min_ess=4,
        reserve=True,
        **kwargs,
    ):
        super().__init__(profiles, **kwargs)
        _number(target, "target", minimum=1e-9)
        _number(horizon, "horizon", integer=True, minimum=1)
        _number(target * horizon, "total budget")
        _number(step_size, "price step")
        _number(prior_mass, "prior mass")
        _number(min_ess, "minimum effective samples", minimum=1)
        names = [p.name for p in self.profiles]
        if set(bounds) != set(names) or type(reserve) is not bool:
            raise ValueError("provide one upper bound per profile and a boolean reserve")
        self.bounds = tuple(bounds[name] for name in names)
        for limit in self.bounds:
            _number(limit, "cost bound")
        if reserve and self.bounds[0] > target:
            raise ValueError("the baseline must fit the per-graph target")
        if not (self.objective.per_token or self.objective.per_request):
            raise ValueError("set a usage price")
        self.target, self.horizon = target, horizon
        self.reserve, self.step_size = reserve, step_size
        self.prior_mass = prior_mass
        groups = defaultdict(list)
        for row in log:
            if not isinstance(row, LoggedAction) or set(row.probabilities) != set(names):
                raise ValueError("logging menu mismatch")
            if min(row.probabilities.values()) <= 0 or row.cost > bounds[row.action]:
                raise ValueError("need full support and compatible cost bounds")
            groups[row.bucket].append(row)
        self._priors = {}
        for bucket, rows in groups.items():
            for i, name in enumerate(names):
                if not any(row.action == name for row in rows):
                    continue
                result = evaluate(rows, {bucket: name})
                if result.ess + 1e-9 >= min_ess:
                    self._priors[bucket, i] = (
                        max(-1, min(1, result.reward.dr)),
                        max(0, min(bounds[name], result.cost.dr)),
                    )
        config = [
            list(map(asdict, self.profiles)),
            asdict(self.objective),
            self.metered,
            self.bounds,
            target,
            horizon,
            step_size,
            reserve,
            prior_mass,
            sorted(self._priors.items()),
            self.discount,
            self.exploration,
            asdict(self.guardrails) if self.guardrails else None,
            self.use_context,
            self.use_transfer,
            self.use_pareto,
        ]
        self._signature = hashlib.sha256(
            json.dumps(config, sort_keys=True).encode()
        ).hexdigest()
        self.price = self.spent = self.completed = 0
        self._locked = False

    @property
    def remaining(self):
        return self.horizon * self.target - self.spent

    def _rank(self, bucket, state, eligible, estimates, target):
        if self._locked:
            raise BudgetError("ledger locked, reconcile usage before starting a new stream")
        if self.completed >= self.horizon:
            raise BudgetError("budget horizon reached")
        hold = (self.horizon - self.completed - 1) * self.bounds[0]
        available = self.remaining - hold
        excluded = []
        adjusted = []
        priors = []
        for i, (n, mean, point, transfer) in enumerate(estimates):
            name = self.profiles[i].name
            if self.reserve and self.bounds[i] > available:
                excluded.append(name)
            cost = point[2] if point else self.bounds[i]
            prior = self._priors.get((bucket, i))
            mass = self.prior_mass * self.discount ** state["round"] if prior else 0
            if mass > 1e-8:
                priors.append(name)
                mean = (n * mean + mass * prior[0]) / (n + mass)
                cost = (n * cost + mass * prior[1]) / (n + mass)
                n += mass
            adjusted.append((n, mean - self.price * cost / self.target, point, transfer))
        allowed = [i for i in eligible if self.profiles[i].name not in excluded]
        if 0 not in allowed:
            raise BudgetError("insufficient baseline reserve")
        return (
            allowed,
            adjusted,
            dict(
                ledger=dict(
                    excluded=excluded,
                    offline=priors,
                    target=self.target,
                    price=self.price,
                    reserve=self.reserve,
                    held=hold if self.reserve else 0,
                )
            ),
        )

    def _decide(self, key_for, scope, context):
        choice = super()._decide(key_for, scope, context)
        # A cancellation, exception or malformed verification cannot silently refund a call.
        self._locked = True
        return choice

    def _update(self, decision, index, metrics):
        cost = metrics["cost"]
        if cost is None or cost > self.bounds[index]:
            raise BudgetError("unknown usage or exceeded profile bound, ledger locked")
        _number(cost, "cost")
        details = super()._update(decision, index, metrics)
        self.spent += cost
        self.completed += 1
        self.price = self._next_price(cost / self.target - 1)
        details["budget"] = details["decision"].pop("ledger")
        details["budget"].update(
            spent=self.spent,
            remaining=self.remaining,
            completed=self.completed,
            horizon=self.horizon,
            bound=self.bounds[index],
            next_price=self.price,
        )
        self._locked = False
        return details

    def _next_price(self, gradient):
        return max(0.0, self.price + self.step_size * gradient)

    def snapshot(self):
        if self._locked or self._running:
            raise BudgetError("cannot checkpoint an unsettled stream")
        return dict(
            version=3,
            signature=self._signature,
            spent=self.spent,
            completed=self.completed,
            price=self.price,
            learner=super().snapshot(),
        )

    def restore(self, data):
        if self._running or self._locked or self.completed:
            raise BudgetError("only restore into a fresh ledger")
        if (
            not isinstance(data, dict)
            or data.get("version") != 3
            or data.get("signature") != self._signature
        ):
            raise ValueError("incompatible budget snapshot")
        price, spent, count = (data.get(k) for k in ("price", "spent", "completed"))
        _number(price, "price")
        _number(spent, "spent")
        _number(count, "completed", integer=True)
        if (
            count > self.horizon
            or spent > count * max(self.bounds)
            or (
                self.reserve
                and spent + (self.horizon - count) * self.bounds[0] > self.horizon * self.target
            )
        ):
            raise ValueError("invalid ledger")
        super().restore(data.get("learner"))
        if sum(s["round"] for s in self._states.values()) != count:
            self._states = {}
            raise ValueError("inconsistent round count")
        self.price, self.spent, self.completed = price, spent, count
