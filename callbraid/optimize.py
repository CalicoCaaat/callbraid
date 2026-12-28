"""Discounted UCB over user-approved, semantically equivalent execution profiles."""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace

from .core import _label, _number, _validate
from .nodes import Fleet
from .team import Predictive, run_team
from .trust import Confidence


@dataclass(frozen=True, slots=True)
class Objective:
    """Relative priorities, normalization targets and caller-defined usage prices."""

    wall: float = 0.35
    tail: float = 0.25
    cost: float = 0.30
    utilization: float = 0.10
    wall_ms: float = 1000
    p95_ms: float = 500
    cost_target: float = 1000
    per_token: float = 1
    per_request: float = 0

    def __post_init__(self):
        for key, value in asdict(self).items():
            _number(
                value, key, minimum=1e-9 if key in ("wall_ms", "p95_ms", "cost_target") else 0
            )
        if not self.total or not math.isfinite(self.total):
            raise ValueError("supply positive objective weights")
        if self.cost and not (self.per_request or self.per_token):
            raise ValueError("set a usage price or turn off the cost weight")

    @property
    def total(self):
        return self.wall + self.tail + self.cost + self.utilization

    def score(self, metrics):
        if metrics["status"] != "ok":
            return -1.0
        cost = metrics["cost"] or 0
        return (
            self.wall / (1 + metrics["wall_ms"] / self.wall_ms)
            + self.tail / (1 + metrics["p95_ms"] / self.p95_ms)
            + self.cost / (1 + cost / self.cost_target)
            + self.utilization * metrics["utilization"]
        ) / self.total


@dataclass(frozen=True, slots=True)
class Profile:
    """Only lower hard limits or substitute a registered equivalent role."""

    name: str
    workers: int | None = None
    routes: Mapping[str, str] = field(default_factory=dict)
    limits: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self):
        _label(self.name)
        if self.workers is not None:
            _number(self.workers, "worker cap", integer=True, minimum=1)
        for source, destination in self.routes.items():
            _label(source)
            _label(destination)
        for pool, limit in self.limits.items():
            _label(pool)
            _number(limit, "profile limit", integer=True, minimum=1)


def measure(result, objective, elapsed, workers, metered=(), valid=True):
    """Evaluate one graph against the original worker budget, including retry time."""
    _number(elapsed, "wall time")
    _number(workers, "workers", integer=True, minimum=1)
    trace = result.trace
    usage = trace["team"]["usage"]
    durations = []
    missing = False
    for row in trace["tools"]:
        durations.extend(a["end"] - a["start"] for a in row["attempts"])
        if row["agent"] in metered or row["name"] in usage:
            record = usage.get(row["name"])
            if not record or not record["requests"] or len(row["attempts"]) != 1:
                missing = True
    durations.sort()
    requests = sum(u["requests"] for u in usage.values())
    tokens = (
        None
        if missing or any(u["tokens"] is None for u in usage.values())
        else sum(u["tokens"] for u in usage.values())
    )
    cost = (
        None
        if missing or (tokens is None and objective.per_token)
        else ((tokens or 0) * objective.per_token + requests * objective.per_request)
    )
    status = (
        "failed"
        if not result.ok
        else "invalid"
        if not valid
        else "unmetered"
        if cost is None and objective.cost
        else "ok"
    )
    metrics = dict(
        wall_ms=elapsed,
        p95_ms=durations[math.ceil(0.95 * len(durations)) - 1],
        utilization=min(1, sum(durations) / (workers * elapsed)) if elapsed else 0.0,
        tokens=tokens,
        requests=None if missing else requests,
        cost=cost,
        status=status,
    )
    metrics["reward"] = objective.score(metrics)
    return metrics


class OnlineScheduler:
    """Choose once per graph. Each completed graph updates only its own workload context."""

    def __init__(
        self, profiles, *, objective=Objective(), metered=(), discount=0.92, exploration=0.08
    ):
        self.profiles = tuple(
            replace(p, routes=dict(p.routes), limits=dict(p.limits)) for p in profiles
        )
        if not self.profiles or len({p.name for p in self.profiles}) != len(self.profiles):
            raise ValueError("expected distinct profiles")
        first = self.profiles[0]
        if first.routes or first.limits or first.workers is not None:
            raise ValueError("first profile must be the unchanged baseline")
        _number(discount, "discount", minimum=0.01)
        _number(exploration, "exploration")
        if discount > 1 or exploration > 1:
            raise ValueError("discount and exploration cannot exceed one")
        self.objective = objective
        self.metered = tuple(sorted(set(metered)))
        self.discount = discount
        self.exploration = exploration
        self._states = {}
        self._running = False

    def _context(self, tasks, roles, scope, workers, caps, policy, nodes):
        signature = [
            scope,
            workers,
            dict(caps),
            [asdict(t) for t in tasks],
            [(r.name, r.pool, dict(r.resources)) for r in roles],
            [asdict(p) for p in self.profiles],
            asdict(self.objective),
            self.metered,
            self.discount,
            self.exploration,
            policy.start,
            dict(policy.targets_ms),
            policy.lookback,
            (
                policy.confidence.half_life,
                policy.confidence.threshold,
                policy.confidence.recovery,
            )
            if policy.confidence
            else None,
            Fleet(nodes).export() if nodes is not None else None,
        ]
        return hashlib.sha256(
            json.dumps(signature, sort_keys=True, allow_nan=False).encode()
        ).hexdigest()

    def snapshot(self):
        """JSON-compatible sufficient statistics only. Keep these local to the workload."""
        return {
            "version": 1,
            "contexts": {
                key: {"round": state["round"], "arms": [list(pair) for pair in state["arms"]]}
                for key, state in self._states.items()
            },
        }

    def restore(self, data):
        if self._running:
            raise RuntimeError("scheduler is busy")
        states = {}
        try:
            if data["version"] != 1:
                raise ValueError("invalid state version")
            for key, state in data["contexts"].items():
                if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
                    raise ValueError("invalid context")
                count = state["round"]
                _number(count, "round", integer=True, minimum=1)
                arms = []
                for mass, total in state["arms"]:
                    _number(mass, "mass")
                    if type(total) not in (int, float):
                        raise ValueError("invalid discounted sum")
                    _number(abs(total), "sum")
                    if mass > count or abs(total) > mass + 1e-8:
                        raise ValueError("invalid discounted reward")
                    arms.append([mass, total])
                if len(arms) != len(self.profiles) or not any(n >= 1 for n, _ in arms):
                    raise ValueError("incompatible profile count")
                states[key] = dict(round=count, arms=arms)
        except (AttributeError, TypeError, KeyError, OverflowError) as exc:
            raise ValueError("malformed learning state") from exc
        self._states = states

    def _select(self, arms):
        for i, (mass, _) in enumerate(arms):
            if mass <= 1e-12:
                return i, "cold" if i == 0 else "explore"
        log = math.log1p(sum(n for n, _ in arms))
        values = [s / n for n, s in arms]
        upper = [
            v + self.exploration * math.sqrt(log / n)
            for v, (n, _) in zip(values, arms, strict=True)
        ]
        choice = max(range(len(arms)), key=upper.__getitem__)
        return choice, "exploit" if values[choice] == max(values) else "explore"

    def _options(self, tasks, roles, capacities, workers, nodes):
        registry = {r.name: r for r in roles}
        if len(registry) != len(roles) or not set(self.metered) <= registry.keys():
            raise ValueError("unknown metered role or duplicate specialist")
        sources = {t.agent for t in tasks}
        choices = []
        for profile in self.profiles:
            if (
                not profile.routes.keys() <= sources
                or not profile.limits.keys() <= capacities.keys()
            ):
                raise ValueError("unknown profile source or resource")
            ceiling = profile.workers or workers
            if ceiling > workers or any(v > capacities[k] for k, v in profile.limits.items()):
                raise ValueError("profile exceeds a hard cap")
            limits = {**capacities, **profile.limits}
            jobs = [replace(t, agent=profile.routes.get(t.agent, t.agent)) for t in tasks]
            rows = []
            for job in jobs:
                if job.agent not in registry:
                    raise ValueError("unregistered profile destination")
                role = registry[job.agent]
                rows.append(
                    dict(
                        name=job.name,
                        agent=job.agent,
                        needs=list(job.needs),
                        pool=role.pool,
                        resources=dict(role.resources),
                    )
                )
            _validate(rows, ceiling, limits)
            if nodes is not None:
                Fleet(nodes).prepare(rows)
            choices.append((jobs, limits, ceiling))
        return choices

    def _decide(self, key_for, scope, context):
        if context is not None:
            raise ValueError("context requires ContextualScheduler")
        key = key_for(scope)
        state = self._states.get(key, dict(round=0, arms=[[0.0, 0.0] for _ in self.profiles]))
        index, reason = self._select(state["arms"])
        return index, reason, (key, state)

    def _update(self, decision, index, metrics):
        key, state = decision
        arms = [[n * self.discount, s * self.discount] for n, s in state["arms"]]
        arms[index][0] += 1
        arms[index][1] += metrics["reward"]
        step = state["round"] + 1
        self._states[key] = dict(round=step, arms=arms)
        return dict(round=step)

    async def run(
        self,
        tasks,
        specialists,
        *,
        capacities,
        scope,
        workers=4,
        policy=None,
        nodes=None,
        title="Online team",
        verify=None,
        context=None,
    ):
        """Run exactly one profile. Validation must be a synchronous predicate on values."""
        if self._running:
            raise RuntimeError("use one scheduler per sequential stream")
        start = time.perf_counter()
        tasks, roles = list(tasks), list(specialists)
        nodes = list(nodes) if nodes is not None else None
        policy = policy or Predictive(confidence=Confidence())
        if not isinstance(policy, Predictive):
            raise ValueError("expected Predictive policy")
        if verify is not None and not callable(verify):
            raise ValueError("expected validation predicate")
        choices = self._options(tasks, roles, capacities, workers, nodes)
        pools = {r.name: r.pool for r in roles}
        active = [{pools[t.agent] for t in jobs} for jobs, _, _ in choices]
        if not set(policy.targets_ms) <= set.union(*active):
            raise ValueError("unknown latency target")

        def key_for(namespace):
            return self._context(tasks, roles, namespace, workers, capacities, policy, nodes)

        index, reason, decision = self._decide(key_for, scope, context)
        jobs, limits, ceiling = choices[index]
        if set(policy.targets_ms) - active[index]:
            policy = replace(
                policy,
                targets_ms={p: v for p, v in policy.targets_ms.items() if p in active[index]},
            )
        self._running = True
        try:
            result = await run_team(
                jobs,
                roles,
                capacities=limits,
                scope=scope,
                workers=ceiling,
                policy=policy,
                nodes=nodes,
                title=title,
            )
            elapsed = (time.perf_counter() - start) * 1000
            valid = True
            if result.ok and verify is not None:
                valid = verify(dict(result.values))
                if not isinstance(valid, bool):
                    raise ValueError("verify must return a bool")
            metrics = measure(result, self.objective, elapsed, workers, self.metered, valid)
            details = self._update(decision, index, metrics)
            result.trace["team"]["learning"] = dict(
                profile=self.profiles[index].name,
                reason=reason,
                **details,
                workers=workers,
                objective=asdict(self.objective),
                **metrics,
            )
            return result
        finally:
            self._running = False
