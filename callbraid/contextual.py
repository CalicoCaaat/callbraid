"""Bucketed contextual UCB with bounded trials and opt-in cross-scope priors."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace

from .core import _label, _number
from .optimize import OnlineScheduler


@dataclass(frozen=True, slots=True)
class Context:
    """Pre-dispatch observations. Use stable, public scope labels."""

    input_tokens: int = 0
    pressure: float = 0
    transfer_from: str | None = None

    def __post_init__(self):
        _number(self.input_tokens, "input tokens", integer=True)
        _number(self.pressure, "pressure")
        if self.pressure > 1:
            raise ValueError("pressure must be in [0,1]")
        if self.transfer_from is not None:
            _label(self.transfer_from)

    @property
    def bucket(self):
        return ("long" if self.input_tokens >= 1024 else "short") + (
            "-busy" if self.pressure >= 0.5 else "-quiet"
        )


@dataclass(frozen=True, slots=True)
class Guardrails:
    """Limits on exploratory decisions and observed performance, not billing guarantees."""

    probe_share: float = 0.35
    max_slowdown: float = 1.8
    max_p95_ms: float | None = None
    max_cost: float | None = None
    cooldown: int = 4

    def __post_init__(self):
        _number(self.probe_share, "probe share")
        if self.probe_share > 1:
            raise ValueError("probe share must be at most 1")
        _number(self.max_slowdown, "max slowdown", minimum=1)
        _number(self.cooldown, "cooldown", integer=True, minimum=1)
        for value in (self.max_p95_ms, self.max_cost):
            if value is not None:
                _number(value, "observed cap")

    def violation(self, point, reference):
        wall, p95, cost, _ = point
        return (
            (reference is not None and wall > reference * self.max_slowdown)
            or (self.max_p95_ms is not None and p95 > self.max_p95_ms)
            or (self.max_cost is not None and cost > self.max_cost)
        )


def pareto_front(points):
    """Names not dominated on wall, P95 and cost (lower), occupancy (higher)."""
    vectors = {}
    for name, values in points.items():
        _label(name)
        wall, tail, cost, busy = values
        for v in (wall, tail, cost, busy):
            _number(v, "Pareto dimension")
        if busy > 1:
            raise ValueError("invalid occupancy")
        vectors[name] = (wall, tail, cost, -busy)

    def dominates(a, b):
        return a != b and all(x <= y for x, y in zip(a, b, strict=True))

    return [k for k, v in vectors.items() if not any(dominates(u, v) for u in vectors.values())]


@dataclass(slots=True)
class _Arm:
    mass: float = 0
    reward: float = 0
    good: float = 0
    sums: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    visits: int = 0
    until: int = 0
    rejected: bool = False

    def decay(self, gamma):
        return replace(
            self,
            mass=self.mass * gamma,
            reward=self.reward * gamma,
            good=self.good * gamma,
            sums=[x * gamma for x in self.sums],
        )

    def estimate(self, source, rounds=0):
        prior = 0
        if (
            source
            and not self.rejected
            and source.good > 0.01
            and source.mass - source.good < 1e-8
        ):
            prior = min(1.0, source.good) * (0.5**self.visits) * (0.90**rounds)
        if prior < 0.01:
            prior = 0
        total = self.mass + prior
        mean = (
            (self.reward + (prior * source.reward / source.mass if prior else 0)) / total
            if total > 1e-10
            else 0
        )
        sums = self.sums
        if prior:
            sums = [
                v + prior * s / source.good for v, s in zip(self.sums, source.sums, strict=True)
            ]
        point = [v / (self.good + prior) for v in sums] if self.good + prior > 1e-10 else None
        if point:
            point[-1] = min(1.0, point[-1])
        return total, mean, point, prior


class ContextualScheduler(OnlineScheduler):
    """One execution per round. A new context starts with the approved baseline."""

    def __init__(
        self,
        profiles,
        *,
        guardrails=Guardrails(),
        use_context=True,
        use_transfer=True,
        use_pareto=True,
        **kwargs,
    ):
        super().__init__(profiles, **kwargs)
        if guardrails is not None and not isinstance(guardrails, Guardrails):
            raise ValueError("expected Guardrails or None")
        self.guardrails = guardrails
        self.use_context = use_context
        self.use_transfer = use_transfer
        self.use_pareto = use_pareto

    def _decide(self, key_for, scope, context):
        context = Context() if context is None else context
        if not isinstance(context, Context) or context.transfer_from == scope:
            raise ValueError("use Context with a distinct source scope")
        bucket = context.bucket if self.use_context else "pooled"
        guard = self.guardrails

        def key(label, group=bucket):
            return key_for([label, group])

        target = key(scope)
        state = self._states.get(
            target,
            dict(round=0, probes=0, rollback=False, arms=[_Arm() for _ in self.profiles]),
        )
        step = state["round"] + 1
        donor = (
            self._states.get(key(context.transfer_from))
            if self.use_transfer and context.transfer_from
            else None
        )
        if not self.use_context and self.use_transfer and context.transfer_from and not donor:
            # Pool a stratified source without conditioning on target features.
            sources = [
                self._states.get(key(context.transfer_from, b))
                for b in ("short-quiet", "short-busy", "long-quiet", "long-busy")
            ]
            sources = [s for s in sources if s]
            if sources:
                pooled = []
                for i in range(len(self.profiles)):
                    rows = [s["arms"][i] for s in sources]
                    pooled.append(
                        _Arm(
                            mass=sum(a.mass for a in rows),
                            reward=sum(a.reward for a in rows),
                            good=sum(a.good for a in rows),
                            sums=[sum(a.sums[j] for a in rows) for j in range(4)],
                            until=max(a.until for a in rows),
                        )
                    )
                donor = dict(arms=pooled)
        estimates = []
        for i, arm in enumerate(state["arms"]):
            other = donor["arms"][i] if donor else None
            estimates.append(
                arm.estimate(other if other and not other.until else None, state["round"])
            )
        reference = state["arms"][0].estimate(None)[2]
        wall = reference[0] if reference else None
        names = [p.name for p in self.profiles]
        eligible = [0]
        blocked = []
        for i, arm in enumerate(state["arms"][1:], 1):
            point = estimates[i][2]
            if guard and (
                arm.until >= step or (point and guard.violation(point, wall) and not arm.until)
            ):
                blocked.append(names[i])
            else:
                eligible.append(i)
        eligible, estimates, extra = self._rank(bucket, state, eligible, estimates, target)
        points = {names[i]: estimates[i][2] for i in eligible if estimates[i][2] is not None}
        front = pareto_front(points)
        candidates = [
            i
            for i in eligible
            if not self.use_pareto or names[i] not in points or names[i] in front
        ]
        mass = sum(x[0] for x in estimates)

        def upper(i):
            n, mean, _, _ = estimates[i]
            if n < 1e-10:
                return math.inf
            return mean + self.exploration * math.sqrt(math.log1p(mass) / n)

        best = max(candidates, key=upper)
        greedy = max(
            (
                i
                for i in candidates
                if state["arms"][i].good > 1e-10 and not state["arms"][i].until
            ),
            key=lambda i: estimates[i][1],
            default=0,
        )
        probe = best != 0 and best != greedy
        reason = "explore" if probe else "exploit"
        gate = "open"
        if step == 1:
            best, reason, gate = 0, "cold", "baseline"
        elif guard and state["rollback"]:
            best, reason, gate = 0, "exploit", "rollback"
        elif guard and probe and state["probes"] + 1 > step * guard.probe_share:
            best, reason, gate = greedy, "exploit", "budget"
        info = dict(
            bucket=bucket,
            gate=gate,
            blocked=blocked,
            front=front,
            priors=[names[i] for i, row in enumerate(estimates) if row[3]],
            points=points,
            pareto=self.use_pareto,
            **extra,
        )
        return best, reason, (target, state, info, reason, wall, donor)

    def _rank(self, bucket, state, eligible, estimates, target):
        return eligible, estimates, {}

    def _update(self, decision, index, metrics):
        target, state, info, reason, wall, donor = decision
        step = state["round"] + 1
        arms = [arm.decay(self.discount) for arm in state["arms"]]
        arm = arms[index]
        arm.visits += 1
        arm.mass += 1
        arm.reward += metrics["reward"]
        valid = metrics["status"] == "ok" and metrics["cost"] is not None
        breach = not valid
        if valid:
            point = [metrics[k] for k in ("wall_ms", "p95_ms", "cost", "utilization")]
            arm.good += 1
            arm.sums = [x + y for x, y in zip(arm.sums, point, strict=True)]
            if self.guardrails:
                breach = self.guardrails.violation(point, wall if index else None)
        if donor and self.profiles[index].name in info["priors"]:
            source = donor["arms"][index]
            if breach or metrics["reward"] < source.reward / source.mass - 0.15:
                arm.rejected = True
        rollback = bool(index and breach and self.guardrails)
        arm.until = step + self.guardrails.cooldown if rollback else 0
        probes = state["probes"] + int(reason == "explore")
        self._states[target] = dict(round=step, probes=probes, rollback=rollback, arms=arms)
        info.update(probes=probes, breach=breach, rejected=arm.rejected)
        return dict(round=step, decision=info)

    def snapshot(self):
        data = {"version": 2, "contexts": {}}
        for key, state in self._states.items():
            data["contexts"][key] = {**state, "arms": [asdict(arm) for arm in state["arms"]]}
        return data

    def restore(self, data):
        if self._running:
            raise RuntimeError("scheduler is busy")
        states = {}
        try:
            if data["version"] != 2:
                raise ValueError("expected contextual snapshot")
            for key, state in data["contexts"].items():
                if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
                    raise ValueError("invalid context")
                step, probes, rollback = state["round"], state["probes"], state["rollback"]
                _number(step, "round", integer=True, minimum=1)
                _number(probes, "probes", integer=True)
                if probes >= step or type(rollback) is not bool:
                    raise ValueError("invalid guard state")
                arms = []
                for values in state["arms"]:
                    arm = _Arm(**values)
                    _number(arm.visits, "visits", integer=True)
                    _number(arm.until, "cooldown", integer=True)
                    _number(arm.mass, "mass")
                    _number(arm.good, "successful mass")
                    _number(arm.reward, "reward", minimum=-arm.mass)
                    if (
                        arm.mass > arm.visits
                        or arm.good > arm.mass
                        or arm.reward > arm.mass
                        or len(arm.sums) != 4
                        or type(arm.rejected) is not bool
                    ):
                        raise ValueError("invalid evidence")
                    for x in arm.sums:
                        _number(x, "sum")
                    if arm.sums[3] > arm.good + 1e-8:
                        raise ValueError("invalid occupancy sum")
                    arms.append(replace(arm, sums=list(arm.sums)))
                if (
                    len(arms) != len(self.profiles)
                    or sum(a.visits for a in arms) != step
                    or not arms[0].visits
                ):
                    raise ValueError("incompatible arms")
                states[key] = dict(round=step, probes=probes, rollback=rollback, arms=arms)
        except (TypeError, KeyError, AttributeError, OverflowError) as exc:
            raise ValueError("invalid contextual state") from exc
        self._states = states
