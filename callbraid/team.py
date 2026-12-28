"""Cooperating specialists, atomic resource budgets and trace-based scheduling."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from .adaptive import Adaptive, _Controller
from .agent import Session
from .core import Run, Tool, _demand, _label, _number, run


@dataclass(frozen=True, slots=True)
class Specialist:
    """A role with an async handler, one primary service and optional extra units."""

    name: str
    handle: Callable[[str, Mapping[str, Any]], Awaitable[Any]]
    pool: str
    resources: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Task:
    name: str
    agent: str
    needs: tuple[str, ...] = ()
    timeout: float | None = None
    retries: int = 0
    backoff: float = 0.1


@dataclass(frozen=True, slots=True)
class Predictive:
    """Pass prior team traces oldest first. No files or global cache are read implicitly."""

    history: Sequence[dict] = ()
    start: int = 2
    targets_ms: Mapping[str, float] = field(default_factory=dict)
    lookback: int = 3

    def __post_init__(self):
        _number(self.start, "start", integer=True, minimum=1)
        _number(self.lookback, "lookback", integer=True, minimum=1)
        if not isinstance(self.history, (list, tuple)) or not isinstance(
            self.targets_ms, Mapping
        ):
            raise ValueError("expected history list and target mapping")
        for key, target in self.targets_ms.items():
            _label(key)
            _number(target, "target_ms", minimum=1e-6)


class _Plan:
    def __init__(self, scope, roles, policy):
        self.scope, self.roles, self.policy = scope, roles, policy
        self.controls = {}
        self.estimates = {}
        self.sources = 0
        self.usage = {}

    def _learn(self, rows, limits):
        # Validate and project each prior trace before using any metadata.
        from .report import _inspect

        durations = defaultdict(list)
        health = defaultdict(lambda: defaultdict(list))
        signatures = {(r["agent"], r["pool"], tuple(sorted(_demand(r).items()))) for r in rows}
        for trace in self.policy.history[-self.policy.lookback :]:
            if not isinstance(trace, dict) or not isinstance(trace.get("team"), dict):
                raise ValueError("history requires a team trace")
            if trace["team"].get("scope") != self.scope:
                continue
            _inspect(trace)
            matched = False
            for row in trace["tools"]:
                role, pool = row["agent"], row["pool"]
                if (role, pool, tuple(sorted(_demand(row).items()))) not in signatures:
                    continue
                for a in row["attempts"]:
                    matched = True
                    duration = a["end"] - a["start"]
                    target = self.policy.targets_ms.get(pool)
                    healthy = a["error"] is None and (target is None or duration <= target)
                    level = a["units"]
                    if level <= limits[pool]:
                        health[pool][level].append(healthy)
                    if a["error"] is None:
                        durations[role].append(duration)
            self.sources += int(matched)
        self.estimates = {role: median(values) for role, values in durations.items()}
        return health

    def prepare(self, rows, order, limits):
        self.rows = {r["name"]: r for r in rows}
        for name, row in self.rows.items():
            row["agent"] = self.roles[name]
        if self.policy is None:
            return rows
        primary = {r["pool"] for r in rows}
        if set(self.policy.targets_ms) - primary:
            raise ValueError("latency targets require a primary resource")
        health = self._learn(rows, limits)
        # A weighted reservation must always fit into an empty resource.
        self.floor = {p: max(_demand(r).get(p, 0) for r in rows) for p in primary}
        for pool in sorted(primary):
            bins = health[pool]
            safe = [
                n
                for n, values in bins.items()
                if len(values) >= 2 and sum(values) / len(values) >= 0.75
            ]
            start = max(safe) if safe else self.policy.start
            ctrl = _Controller(Adaptive(start, self.policy.targets_ms.get(pool)), limits[pool])
            # Back off exploration if larger batches were unreliable in the past.
            if any(
                n > ctrl.limit and len(values) >= 2 and sum(values) / len(values) < 0.75
                for n, values in bins.items()
            ):
                ctrl.probe_at = ctrl.limit + 1
            self.controls[pool] = ctrl

        if not self.estimates:
            return rows
        # Rank by predicted remaining critical path, keeping declaration order for ties.
        fallback = median(self.estimates.values())
        rank = defaultdict(float)
        for name in reversed(order):
            row = self.rows[name]
            rank[name] += self.estimates.get(row["agent"], fallback)
            for parent in row["needs"]:
                rank[parent] = max(rank[parent], rank[name])
        return sorted(rows, key=lambda row: -rank[row["name"]])

    def configure(self, queue):
        for pool, ctrl in self.controls.items():
            queue.limits[pool] = max(self.floor[pool], ctrl.limit)

    def ticket(self, queue, name):
        pool = self.rows[name]["pool"]
        level = queue.used[pool]
        ctrl = self.controls.get(pool)
        tag = (ctrl.epoch, ctrl.limit, level >= ctrl.limit) if ctrl else None
        return pool, level, tag

    def observe(self, samples):
        feedback = defaultdict(list)
        for _, name, (pool, level, tag), duration, signal in samples:
            self.rows[name]["attempts"][-1]["units"] = level
            if tag:
                feedback[pool].append((tag, duration, signal))
        for pool, results in feedback.items():
            self.controls[pool].observe(samples[-1][0], results)

    def export(self):
        return dict(
            scope=self.scope,
            sources=self.sources,
            estimates_ms=self.estimates,
            windows={k: v.export() for k, v in self.controls.items()},
            usage=self.usage,
        )


async def run_team(
    tasks: Iterable[Task],
    specialists: Iterable[Specialist],
    *,
    capacities: Mapping[str, int],
    scope: str,
    workers: int = 4,
    policy: Predictive | None = None,
    title: str = "Agent team",
) -> Run:
    """Only direct parent outputs are handed to each role. Return answers and a timing trace."""
    _label(scope)
    if policy is not None and not isinstance(policy, Predictive):
        raise ValueError("policy must be Predictive or None")
    registry = {}
    for member in specialists:
        _label(member.name)
        _label(member.pool)
        if member.name in registry or not callable(member.handle):
            raise ValueError("duplicate or invalid specialist")
        registry[member.name] = member
    tasks = list(tasks)
    for task in tasks:
        _label(task.agent)
        _label(task.name)
        if task.agent not in registry:
            raise ValueError(f"unknown specialist: {task.agent}")
    plan = _Plan(scope, {t.name: t.agent for t in tasks}, policy)

    def bind(task):
        member = registry[task.agent]

        async def handle(inputs):
            value = await member.handle(task.name, inputs)
            if isinstance(value, Session):
                turns = value.trace["turns"]
                counts = [
                    turn[key]
                    for turn in turns
                    for key in ("prompt_tokens", "completion_tokens")
                ]
                plan.usage[task.name] = dict(
                    requests=len(turns), tokens=None if None in counts else sum(counts)
                )
                if not value.ok:
                    raise RuntimeError("agent session did not finish")
                return value.answer
            return value

        return Tool(
            task.name,
            handle,
            task.needs,
            member.pool,
            timeout=task.timeout,
            retries=task.retries,
            backoff=task.backoff,
            resources=member.resources,
        )

    result = await run(
        [bind(t) for t in tasks], workers=workers, limits=capacities, title=title, _plan=plan
    )
    result.trace["team"] = plan.export()
    return result
