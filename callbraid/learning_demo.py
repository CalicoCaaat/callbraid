"""Synthetic, offline repeated DAG with a faster or cheaper implementation."""

import asyncio
import random

from .contextual import Context, ContextualScheduler, Guardrails
from .optimize import Objective, OnlineScheduler, Profile
from .team import Predictive
from .trust import Confidence

PRIORITIES = {
    "speed": (0.70, 0.20, 0.05, 0.05),
    "budget": (0.10, 0.10, 0.75, 0.05),
    "balanced": (0.35, 0.35, 0.20, 0.10),
}
ROUTES = {"left": "local", "right": "compact"}
METERED = ("left", "right", "compact")


def learner(priority, probe_share=None):
    objective = Objective(
        *PRIORITIES[priority], wall_ms=100, p95_ms=40, cost_target=1000, per_request=20
    )
    cls = OnlineScheduler if probe_share is None else ContextualScheduler
    return cls(
        [
            Profile("default"),
            Profile("paced", limits={"work": 2}),
            Profile("economy", routes=ROUTES),
        ],
        objective=objective,
        metered=METERED,
        discount=0.85,
        exploration=0.075,
        **(
            {"guardrails": Guardrails(probe_share=probe_share)}
            if probe_share is not None
            else {}
        ),
    )


def synthetic(lib, seed, capacity):
    """All branches return the same deterministic answers. Only time and metering differ."""
    rng = random.Random(seed)
    delays = {str(i): rng.randint(13, 19) for i in range(12)}
    jobs = [lib.Task(str(i), "left" if i % 2 == 0 else "right") for i in range(12)]
    jobs.append(lib.Task("join", "merge", tuple(j.name for j in jobs)))
    active = 0

    def bind(role):
        async def work(name, parents):
            nonlocal active
            if role == "merge":
                return sum(int(v) for v in parents.values())
            active += 1
            try:
                extra = {"local": 29, "compact": 25}.get(role, 0)
                await asyncio.sleep(
                    (delays[name] + extra + 45 * max(0, active - capacity)) / 1000
                )
                answer = str(int(name) + 1)
                if role == "local":
                    return answer
                tokens = 40 if role == "compact" else 160
                return lib.Session(
                    answer,
                    {"turns": [{"prompt_tokens": tokens - 1, "completion_tokens": 1}]},
                    "stop",
                )
            finally:
                active -= 1

        return lib.Specialist(role, work, "cpu" if role == "merge" else "work")

    return (
        jobs,
        [bind(r) for r in ("left", "right", "local", "compact", "merge")],
        {"work": 6, "cpu": 1},
    )


def verified(values):
    return values.get("join") == 78 and all(values.get(str(i)) == str(i + 1) for i in range(12))


async def learn_demo(
    priority, rounds, state=None, *, probe_share=None, scope="demo", transfer_from=None
):
    import callbraid as cb

    optimizer = learner(priority, probe_share)
    if state is not None:
        optimizer.restore(state)
    prior = []
    for i in range(rounds):
        busy = probe_share is not None and i % 2 == 1
        tasks, roles, caps = synthetic(cb, 6000 + i, 2 if busy else 6)
        result = await optimizer.run(
            tasks,
            roles,
            capacities=caps,
            scope=scope,
            context=Context(159, 0.8 if busy else 0.2, transfer_from)
            if probe_share is not None
            else None,
            workers=6,
            policy=Predictive(
                history=prior[-3:], start=6, targets_ms={"work": 55}, confidence=Confidence()
            ),
            verify=verified,
            title=(
                "Contextual scheduling / "
                if probe_share is not None
                else "Online scheduling / "
            )
            + priority,
        )
        if not result.ok:
            raise RuntimeError("invalid demo result")
        prior.append(result.trace)
        item = result.trace["team"]["learning"]
        if "decision" in item:
            d = item["decision"]
            print(
                f"{d['bucket']} {d['gate']} | priors {len(d['priors'])} | Pareto {', '.join(d['front']) or '-'}"
            )
        print(
            f"{item['round']:3}  {item['profile']:10} {item['reason']:8} {item['wall_ms']:6.1f} ms  {item['tokens']:4} simulated tokens  reward {item['reward']:.3f}"
        )
    return prior, optimizer.snapshot()


async def budget_demo(rounds, target, *, tail_ms=None):
    from dataclasses import replace

    import callbraid as cb

    cls = cb.BudgetedScheduler if tail_ms is None else cb.RiskScheduler
    scheduler = cls(
        [Profile("economy"), Profile("quick", routes={v: k for k, v in ROUTES.items()})],
        target=target,
        horizon=rounds,
        bounds={"economy": 240, "quick": 1920},
        objective=Objective(*PRIORITIES["speed"], wall_ms=100, p95_ms=40, cost_target=1000),
        metered=METERED,
        **({} if tail_ms is None else dict(risk=cb.RiskPolicy(tail_ms=tail_ms))),
    )
    traces = []
    for step in range(rounds):
        tasks, roles, caps = synthetic(cb, 8000 + step, 6)
        jobs = [replace(t, agent=ROUTES.get(t.agent, t.agent)) for t in tasks]
        run = await scheduler.run(
            jobs,
            roles,
            capacities=caps,
            scope="budget-demo",
            workers=6,
            policy=Predictive(start=6),
            verify=verified,
            title="Token budget",
        )
        item = run.trace["team"]["learning"]
        ledger = item["budget"]
        if tail_ms is not None:
            risk = item["risk"]
            print(
                f"{risk['band']} | step {risk['step']:.3f} | alerts {', '.join(risk['alerts']) or '-'}"
            )
        print(
            f"{step + 1:3} {item['profile']:8} spent {ledger['spent']}  remaining {ledger['remaining']}  held {ledger['held']}  price {ledger['next_price']:.3f}"
        )
        traces.append(run.trace)
    return traces, scheduler.snapshot()
