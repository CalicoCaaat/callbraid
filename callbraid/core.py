"""An asyncio executor with a small scheduling kernel shared by offline replay."""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from types import MappingProxyType
from typing import Any

from .adaptive import Adaptive, Overloaded, _controller


@dataclass(frozen=True, slots=True)
class Tool:
    """One call site. Use a unique name for each invocation in the graph."""

    name: str
    call: Callable[[Mapping[str, Any]], Awaitable[Any]]
    needs: tuple[str, ...] = ()
    pool: str | None = None
    timeout: float | None = None
    retries: int = 0
    backoff: float = 0.1
    retry_on: tuple[type[Exception], ...] = (TimeoutError, ConnectionError)
    resources: Mapping[str, int] = field(default_factory=dict)


@dataclass
class Run:
    """Results stay in memory, separately from the exportable timing trace."""

    values: dict[str, Any]
    trace: dict
    _origin: float = field(default=0.0, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        learning = self.trace.get("team", {}).get("learning", {})
        return learning.get("status") != "invalid" and all(
            row["status"] == "ok" for row in self.trace["tools"]
        )


def _number(value, label, *, integer=False, minimum=0):
    if (
        type(value) not in ((int,) if integer else (int, float))
        or not math.isfinite(value)
        or value < minimum
    ):
        raise ValueError(f"invalid {label}: {value!r}")


def _label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("expected a nonblank label of at most 160 characters")


def _demand(row):
    """Combine one optional primary slot with additional weighted reservations."""
    extra = row.get("resources", {})
    if not isinstance(extra, dict):
        raise ValueError("resources must be a mapping")
    demand = dict(extra)
    if row["pool"] is not None:
        _label(row["pool"])
        if row["pool"] in demand:
            raise ValueError("primary pool repeated in resources")
        demand[row["pool"]] = 1
    return demand


def _validate(rows, workers, limits):
    _number(workers, "workers", integer=True, minimum=1)
    if not isinstance(limits, dict):
        raise ValueError("limits must be a mapping")
    for pool, limit in limits.items():
        _label(pool)
        _number(limit, "pool limit", integer=True, minimum=1)
    if not rows:
        raise ValueError("empty graph")
    names = set()
    for row in rows:
        name = row["name"]
        _label(name)
        if name in names:
            raise ValueError(f"duplicate name: {name}")
        names.add(name)
        for pool, cost in _demand(row).items():
            _label(pool)
            _number(cost, "resource units", integer=True, minimum=1)
            if pool not in limits:
                raise ValueError(f"missing limit for pool: {pool}")
            if cost > limits[pool]:
                raise ValueError(f"impossible demand for pool: {pool}")
        if not isinstance(row["needs"], list):
            raise ValueError("needs must be a list")
        for dep in row["needs"]:
            _label(dep)
        if len(set(row["needs"])) != len(row["needs"]):
            raise ValueError(f"duplicate dependency: {name}")
    graph = {r["name"]: r["needs"] for r in rows}
    for name, deps in graph.items():
        for dep in deps:
            if dep not in names:
                raise ValueError(f"{name} needs unknown tool: {dep}")
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError(f"dependency cycle: {exc.args[1]}") from None


class _Queue:
    """Admit the first eligible task in declaration order, bypassing full pools."""

    def __init__(self, rows, workers, limits, order):
        self.rows = {row["name"]: row for row in rows}
        self.order = order
        self.workers = workers
        self.limits = limits
        self.active = set()
        self.used = Counter()
        self.demand = {r["name"]: _demand(r) for r in rows}
        self.done = {}
        self.after = {}

    def admit(self, now, place=None):
        for name in self.order:
            if name not in self.done and any(
                self.done.get(dep) in ("error", "skipped") for dep in self.rows[name]["needs"]
            ):
                self.done[name] = "skipped"
        for name, row in self.rows.items():
            if len(self.active) >= self.workers:
                break
            if name in self.done or name in self.active or self.after.get(name, 0) > now:
                continue
            if any(self.done.get(dep) != "ok" for dep in row["needs"]):
                continue
            demand = self.demand[name]
            if any(self.used[k] + cost > self.limits[k] for k, cost in demand.items()):
                continue
            if place is not None and not place(row):
                continue
            self.after.pop(name, None)
            self.active.add(name)
            self.used.update(demand)
            yield name

    def finish(self, name, outcome, retry_at=None):
        self.active.remove(name)
        self.used.subtract(self.demand[name])
        if retry_at is None:
            self.done[name] = outcome
        else:
            self.after[name] = retry_at

    def wake(self, now):
        return min((t for t in self.after.values() if t > now), default=math.inf)


async def run(
    tools: Iterable[Tool],
    *,
    workers: int = 4,
    limits: Mapping[str, int] | None = None,
    title: str = "Agent run",
    adaptive: Adaptive | None = None,
    _plan=None,
) -> Run:
    """Execute a fixed DAG. All durations in the exported trace are milliseconds."""
    _label(title)
    limits = dict(limits or {})
    rows = []
    specs = {}
    for tool in tools:
        if not isinstance(tool, Tool) or not callable(tool.call):
            raise ValueError("expected a Tool with an async callable")
        _label(tool.name)
        if not isinstance(tool.needs, (tuple, list)):
            raise ValueError("needs must be a tuple or list")
        if tool.timeout is not None:
            _number(tool.timeout, "timeout")
            if tool.timeout == 0:
                raise ValueError("timeout must be positive")
        _number(tool.retries, "retries", integer=True)
        _number(tool.backoff, "backoff")
        if not isinstance(tool.retry_on, tuple) or not all(
            isinstance(cls, type) and issubclass(cls, Exception) for cls in tool.retry_on
        ):
            raise ValueError("retry_on requires a tuple of Exception classes")
        specs[tool.name] = tool
        rows.append(dict(name=tool.name, pool=tool.pool, needs=list(tool.needs), attempts=[]))
        if not isinstance(tool.resources, Mapping):
            raise ValueError("resources must be a mapping")
        if tool.resources:
            rows[-1]["resources"] = dict(tool.resources)
    order = _validate(rows, workers, limits)
    scheduled = _plan.prepare(rows, order, limits) if _plan else rows
    queue = _Queue(scheduled, workers, limits.copy(), order)
    values = {}
    origin = time.perf_counter()
    control = _controller(adaptive, workers, origin)

    def clock():
        return round((time.perf_counter() - origin) * 1000, 4)

    async def invoke(name):
        tool = specs[name]
        inputs = MappingProxyType({dep: values[dep] for dep in queue.rows[name]["needs"]})
        attempt = {"start": clock(), "error": None}
        signal = "ok"
        try:
            async with asyncio.timeout(tool.timeout):
                values[name] = await tool.call(inputs)
        except Exception as exc:
            signal = "overload" if isinstance(exc, (Overloaded, TimeoutError)) else "error"
            attempt["error"] = type(exc).__name__
            if (
                isinstance(exc, tool.retry_on)
                and len(queue.rows[name]["attempts"]) < tool.retries
            ):
                attempt["retry_ms"] = tool.backoff * 1000
        attempt["end"] = clock()
        return attempt, signal

    pending = {}
    try:
        while len(queue.done) < len(rows):
            now = clock()
            if control:
                queue.workers = control.limit
            watch = _plan.configure(queue, now) if _plan else math.inf
            admitted = list(
                queue.admit(now, _plan.fleet.place if _plan and _plan.fleet else None)
            )
            ticket = None
            if control:
                ticket = (control.epoch, control.limit, len(queue.active) == control.limit)
            for name in admitted:
                if _plan:
                    ticket = _plan.ticket(queue, name, now)
                pending[asyncio.create_task(invoke(name))] = (name, ticket)
            if _plan and admitted and _plan.guards:
                watch = min(watch, _plan.configure(queue, now))
            delay = max(0, (min(watch, queue.wake(now)) - clock()) / 1000)
            if not pending:
                if len(queue.done) == len(rows):
                    break
                await asyncio.sleep(delay)
                continue
            completed, _ = await asyncio.wait(
                pending,
                timeout=None if math.isinf(delay) else delay,
                return_when=asyncio.FIRST_COMPLETED,
            )
            samples = []
            for task in completed:
                name, ticket = pending.pop(task)
                attempt, signal = task.result()
                if control or _plan:
                    samples.append(
                        (
                            attempt["end"],
                            name,
                            ticket,
                            attempt["end"] - attempt["start"],
                            signal,
                        )
                    )
                queue.rows[name]["attempts"].append(attempt)
                retry_at = None
                if "retry_ms" in attempt:
                    retry_at = attempt["end"] + attempt["retry_ms"]
                queue.finish(name, "error" if attempt["error"] else "ok", retry_at)
            if samples:
                samples.sort()
                if _plan:
                    _plan.observe(samples)
                else:
                    at = (origin - control.origin) * 1000 + samples[-1][0]
                    control.observe(
                        at,
                        [
                            (ticket, duration, signal)
                            for _, _, ticket, duration, signal in samples
                        ],
                    )
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    for row in rows:
        row["status"] = queue.done[row["name"]]
    trace = dict(version=1, title=title, workers=workers, limits=limits, tools=rows)
    if control and control.origin == origin:
        trace["adaptive"] = control.export()
    return Run(values, trace, origin)
