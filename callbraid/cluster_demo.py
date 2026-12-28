"""Launch isolated worker processes with private loopback endpoints."""

import asyncio
import multiprocessing
import secrets
from contextlib import contextmanager
from dataclasses import replace

from .chat import ChatClient
from .crew_demo import EXPECTED, inventory_team
from .nodes import Node, serve
from .team import Predictive, Specialist, Task, run_team
from .trust import Confidence


def workload(kind, key=None):
    if kind == "flash":
        return inventory_team(ChatClient.deepseek(key_file=key, max_tokens=64))
    if kind == "inventory":
        return inventory_team()
    if kind != "skew":
        raise ValueError("unknown workload")

    async def work(name, inputs):
        if name == "merge":
            return sum(inputs.values())
        await asyncio.sleep(0.020 if int(name) % 2 else 0.060)
        return 1

    jobs = [Task(str(i), "read") for i in range(24)]
    jobs.append(Task("merge", "reduce", tuple(j.name for j in jobs)))
    return (
        jobs,
        [
            Specialist("read", work, "cpu", {"ram": 2}),
            Specialist("reduce", work, "cpu", {"ram": 1}),
        ],
        {"cpu": 4, "ram": 8},
    )


def manifest(kind):
    if kind == "flash":
        specs = [(2, {"flash": 2}, ("North", "Holds")), (1, {"flash": 1}, ("South", "Planner"))]
    elif kind == "inventory":
        specs = [
            (2, {"inventory": 1, "ledger": 1, "memory": 3}, ("North", "Holds")),
            (1, {"inventory": 1, "cpu": 1, "memory": 2}, ("South", "Planner")),
        ]
    else:
        specs = [
            (2, {"cpu": 2, "ram": 4}, ("read",)),
            (2, {"cpu": 2, "ram": 4}, ("read", "reduce")),
        ]
    return [
        Node(name, 0, slots, caps, roles, secrets.token_hex(32))
        for name, (slots, caps, roles) in zip(("west", "east"), specs, strict=True)
    ]


def _process(pipe, kind, node, key):
    async def start():
        _, roles, _ = workload(kind, key)
        server = await serve(node, roles)
        async with server:
            pipe.send(server.sockets[0].getsockname()[1])
            await asyncio.to_thread(pipe.recv)

    asyncio.run(start())


@contextmanager
def workers(kind="inventory", key=None):
    """Start two local processes. Their startup is outside any trial timing."""
    ctx = multiprocessing.get_context("spawn")
    children = []
    bound = []
    try:
        for node in manifest(kind):
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=_process, args=(child, kind, node, key))
            proc.start()
            child.close()
            children.append((proc, parent))
            if not parent.poll(20):
                raise RuntimeError("worker startup timed out")
            bound.append(replace(node, port=parent.recv()))
        yield bound
    finally:
        for proc, conn in children:
            try:
                conn.send(None)
            except OSError:
                pass
            conn.close()
            proc.join(4)
            if proc.is_alive():
                proc.terminate()
                proc.join()


async def cluster_run(history):
    jobs, roles, caps = workload("inventory")
    with workers() as nodes:
        result = await run_team(
            jobs,
            roles,
            capacities=caps,
            scope="inventory-cluster",
            workers=3,
            title="Inventory / Two workers",
            nodes=nodes,
            policy=Predictive(history=history, confidence=Confidence()),
        )
    if result.values != EXPECTED:
        raise RuntimeError("inventory validation failed")
    return result
