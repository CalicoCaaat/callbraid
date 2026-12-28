"""Registered role calls over loopback TCP. Use authenticated SSH forwarding across hosts."""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from .agent import Session
from .core import _demand, _label, _number

_SIZE = 1024 * 1024


class Unavailable(ConnectionError):
    """A connection failed before dispatch or the worker explicitly declined the task."""


class OutcomeUnknown(RuntimeError):
    """An operation may have run. Never retry automatically."""


class RemoteError(RuntimeError):
    """The worker could not complete the registered operation."""


def _encode(value):
    data = json.dumps(value, allow_nan=False, separators=(",", ":")).encode() + b"\n"
    if len(data) > _SIZE:
        raise ValueError("worker message exceeds 1 MiB")
    return data


async def _read(reader):
    raw = await reader.readuntil(b"\n")
    if len(raw) > _SIZE:
        raise ValueError("worker message exceeds 1 MiB")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


@dataclass(frozen=True, slots=True)
class Node:
    """Local endpoint or SSH tunnel, with a static role and capacity manifest."""

    name: str
    port: int
    slots: int
    capacities: Mapping[str, int]
    roles: tuple[str, ...]
    token: str = field(repr=False)
    timeout: float = 60

    def __post_init__(self):
        _label(self.name)
        _number(self.port, "port", integer=True)
        _number(self.slots, "slots", integer=True, minimum=1)
        _number(self.timeout, "node timeout", minimum=0.001)
        if self.port > 65535 or not self.roles or isinstance(self.roles, str):
            raise ValueError("invalid node manifest")
        for key, value in self.capacities.items():
            _label(key)
            _number(value, "node capacity", integer=True, minimum=1)
        for role in self.roles:
            _label(role)
        if not isinstance(self.token, str) or not self.token.isascii() or len(self.token) < 32:
            raise ValueError("use a random worker token of at least 32 ASCII characters")

    async def call(self, role, name, inputs):
        nonce = secrets.token_hex(16)
        message = _encode(
            dict(token=self.token, id=nonce, role=role, name=name, parents=dict(inputs))
        )
        try:
            async with asyncio.timeout(min(5, self.timeout)):
                reader, writer = await asyncio.open_connection(
                    "127.0.0.1", self.port, limit=_SIZE
                )
        except OSError:
            raise Unavailable("worker unavailable") from None
        try:
            async with asyncio.timeout(self.timeout):
                writer.write(message)
                await writer.drain()
                reply = await _read(reader)
                if reply["id"] != nonce:
                    raise ValueError("unexpected reply")
                status = reply["status"]
                if status == "busy":
                    raise Unavailable("worker declined before execution")
                if status == "failed":
                    raise RemoteError("worker handler failed")
                if status != "ok":
                    raise ValueError("invalid status")
                if "turns" in reply:
                    return Session(reply["value"], {"turns": reply["turns"]}, "stop")
                return reply["value"]
        except Unavailable:
            raise
        except (
            OSError,
            ValueError,
            KeyError,
            RecursionError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            raise OutcomeUnknown("worker response lost or invalid") from None
        finally:
            writer.close()


def _fits(node, used, count, demand):
    return count < node.slots and all(
        used[k] + n <= node.capacities.get(k, 0) for k, n in demand.items()
    )


async def serve(node, specialists):
    """Return an asyncio.Server. Only explicitly registered roles can run."""
    registry = {member.name: member for member in specialists}
    costs = {}
    for role in node.roles:
        if role not in registry or not callable(registry[role].handle):
            raise ValueError("missing worker handler")
        member = registry[role]
        _label(member.pool)
        cost = _demand(dict(pool=member.pool, resources=dict(member.resources)))
        for value in cost.values():
            _number(value, "cost", integer=True, minimum=1)
        if not _fits(node, Counter(), 0, cost):
            raise ValueError("handler demand exceeds node capacity")
        costs[role] = cost
    used = Counter()
    active = 0

    async def accept(reader, writer):
        nonlocal active
        try:
            async with asyncio.timeout(5):
                request = await _read(reader)
                if not hmac.compare_digest(request["token"], node.token):
                    return
                role = request["role"]
                name = request["name"]
                _label(name)
                cost = costs[role]
                parents = MappingProxyType(request["parents"])
                response = dict(id=request["id"], status="busy")
            if _fits(node, used, active, cost):
                used.update(cost)
                active += 1
                try:
                    async with asyncio.timeout(node.timeout):
                        value = await registry[role].handle(name, parents)
                        if isinstance(value, Session):
                            if not value.ok:
                                raise RemoteError()
                            response["turns"] = [
                                {k: t[k] for k in ("prompt_tokens", "completion_tokens")}
                                for t in value.trace["turns"]
                            ]
                            value = value.answer
                        response.update(value=value, status="ok")
                except Exception:
                    response = dict(id=request["id"], status="failed")
                finally:
                    active -= 1
                    used.subtract(cost)
            writer.write(_encode(response))
            await writer.drain()
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            RecursionError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(accept, "127.0.0.1", node.port, limit=_SIZE)


class Fleet:
    """Central placement with a second admission check at the worker."""

    def __init__(self, nodes):
        self.nodes = {}
        for n in nodes:
            if not n.port or n.name in self.nodes:
                raise ValueError("use unique names and bound ports")
            self.nodes[n.name] = n
        self.count = Counter()
        self.used = {k: Counter() for k in self.nodes}
        self.down = set()
        self.assigned = {}
        self.eligible = {}

    def prepare(self, rows):
        for row in rows:
            choices = [
                n
                for n in self.nodes.values()
                if row["agent"] in n.roles and _fits(n, Counter(), 0, _demand(row))
            ]
            if not choices:
                raise ValueError("no node can run " + row["name"])
            self.eligible[row["name"]] = choices

    def place(self, row):
        name = row["name"]
        demand = _demand(row)
        available = [n for n in self.eligible[name] if n.name not in self.down]
        if not available:
            self.assigned[name] = None
            return True

        def load(n):
            return max(
                self.count[n.name] / n.slots,
                *(self.used[n.name][k] / n.capacities[k] for k in demand),
            )

        candidates = [
            n for n in available if _fits(n, self.used[n.name], self.count[n.name], demand)
        ]
        if not candidates:
            return False
        node = min(candidates, key=load)
        self.assigned[name] = node
        self.count[node.name] += 1
        self.used[node.name].update(demand)
        return True

    async def call(self, name, role, inputs, deadline_seconds):
        node = self.assigned[name]
        if node is None:
            raise Unavailable("no remaining worker")
        try:
            async with asyncio.timeout(deadline_seconds):
                return await node.call(role, name, inputs)
        except TimeoutError:
            raise OutcomeUnknown("worker deadline expired") from None

    def release(self, row):
        node = self.assigned.pop(row["name"])
        if node is None:
            return
        attempt = row["attempts"][-1]
        attempt["node"] = node.name
        self.count[node.name] -= 1
        self.used[node.name].subtract(_demand(row))
        if attempt["error"] in ("Unavailable", "OutcomeUnknown"):
            self.down.add(node.name)

    def export(self):
        return {
            name: dict(slots=n.slots, capacities=dict(n.capacities), roles=list(n.roles))
            for name, n in self.nodes.items()
        }
