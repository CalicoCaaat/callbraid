"""A four-way handoff with local or opt-in DeepSeek specialists."""

import asyncio

from .agent import agent
from .chat import ChatError
from .team import Specialist, Task, run_team

ROLES = ("North", "South", "Holds", "Planner")
VALUES = {"North": (7, 12), "South": (8, 3), "Holds": (4, 2)}
EXPECTED = {"North": 19, "South": 11, "Holds": 6, "Planner": 24}


def inventory_team(client=None, *, compact=False):
    """Return a fresh isolated role handler for each branch of a synthetic order."""

    def bind(role):
        async def handle(_task, handoff):
            if role == "Planner":
                n, s, h = (int(handoff[name]) for name in ROLES[:3])
                expression = f"{n} + {s} - {h}"
                answer = n + s - h
            else:
                a, b = VALUES[role]
                expression = f"{a} + {b}"
                answer = a + b
            if client is None:
                await asyncio.sleep(
                    {"North": 0.19, "South": 0.14, "Holds": 0.09, "Planner": 0.12}[role]
                )
                return answer
            prompt = (
                f"You are the {role} inventory specialist. Compute {expression}. "
                "Reply only with the integer, without punctuation."
            )
            if compact:
                prompt = f"{expression} = ? Integer only."
            session = await agent(prompt, model=client, tools=[], handlers={}, max_requests=1)
            if not session.ok or (session.answer or "").strip() != str(answer):
                raise ChatError("incorrect inventory result")
            return session

        return handle

    tasks = [Task(role, role, ROLES[:3] if role == "Planner" else ()) for role in ROLES]
    if client is not None:
        return tasks, [Specialist(r, bind(r), "flash") for r in ROLES], {"flash": 3}
    return (
        tasks,
        [
            Specialist("North", bind("North"), "inventory", {"memory": 2}),
            Specialist("South", bind("South"), "inventory", {"memory": 2}),
            Specialist("Holds", bind("Holds"), "ledger", {"memory": 1}),
            Specialist("Planner", bind("Planner"), "cpu", {"memory": 1}),
        ],
        {"inventory": 2, "ledger": 1, "cpu": 1, "memory": 3},
    )


async def inventory_run(client=None, *, policy=None):
    tasks, roles, caps = inventory_team(client)
    result = await run_team(
        tasks,
        roles,
        capacities=caps,
        workers=3,
        policy=policy,
        scope="stock-flash" if client else "stock-offline",
        title="DeepSeek Flash / Inventory team" if client else "Inventory team",
    )
    if not result.ok or {k: int(v) for k, v in result.values.items()} != EXPECTED:
        raise ChatError("team inventory verification failed")
    return result
