# Online scheduling for recurring teams

Use this when a workflow repeats and the best choice depends on capacity or on how much you value cost relative to latency. The learner executes exactly one approved option each round. Exploration uses real work, including paid calls when handlers contact a provider. A fixed profile is preferable when you already know which option wins.

## Start locally

```sh
python -m callbraid learn --priority budget --rounds 8 --out out/first
python -m callbraid learn --priority budget --rounds 4 --resume out/first/state.json --out out/next
```

The demo is offline. Choose `speed`, `budget` or `balanced`. Each output directory contains the last trace, an HTML report, a list of decisions in `rounds.json` and a JSON snapshot in `state.json`. A resumed demo restores discounted statistics. Its short-term pool history starts empty and its task generator restarts. Changing priority selects a separate context.

## Use the API

This example runs four independent reads and a merge. It learns between the unmodified service and a two-slot cap. The service adds delay when overloaded.

```python
import asyncio
from callbraid import Confidence, Objective, OnlineScheduler, Predictive, Profile, Specialist, Task


async def main():
    busy = 0

    async def read(name, parents):
        nonlocal busy
        busy += 1
        try:
            await asyncio.sleep(.01 if busy <= 2 else .08)
            return int(name)
        finally:
            busy -= 1

    async def merge(name, parents):
        return sum(parents.values())

    tasks = [Task(str(i), "reader") for i in range(4)]
    tasks.append(Task("total", "merge", tuple(t.name for t in tasks)))
    team = [Specialist("reader", read, "api"), Specialist("merge", merge, "cpu")]
    scheduler = OnlineScheduler(
        [Profile("default"), Profile("paced", limits={"api": 2})],
        objective=Objective(wall=.5, tail=.4, cost=0, utilization=.1, wall_ms=40, p95_ms=30),
    )
    history = []
    for _ in range(8):
        run = await scheduler.run(
            tasks, team, capacities={"api": 4, "cpu": 1}, workers=4, scope="read-v1",
            policy=Predictive(history=history[-3:], start=4, targets_ms={"api": 40},
                              confidence=Confidence()),
            verify=lambda values: values["total"] == 6,
        )
        assert run.ok
        history.append(run.trace)
        print(run.trace["team"]["learning"]["profile"])


asyncio.run(main())
```

The first profile is always the unmodified baseline. A profile can lower `workers`, lower named `limits`, or map roles to registered alternatives with `routes={"reader": "compact-reader"}`. Mappings are single-step substitutions, applied to every task using that role. Task names, dependencies, retry settings and timeouts remain intact. All profiles must fit the original budgets and any supplied [worker manifests](cluster.md). The coordinator does not generate handlers, change prompts itself or infer that two implementations are equivalent. Check the output contract for every alternative before enabling it.

Pass a synchronous `verify(values) -> bool` to reject wrong answers. A false result sets `run.ok` to false and penalizes the option. Execution failures also score −1. A cancelled run or a predicate that raises produces no observation. Validation happens after execution and cannot undo side effects.

## Define the trade-off

Use nonnegative weights. Each observed cost or duration receives a bounded score relative to its target. A value equal to the target earns half credit for that dimension. The targets are scaling constants, not hard deadlines or spending limits.

```text
quality(x, target) = 1 / (1 + x / target)
cost = reported_tokens × per_token + reported_requests × per_request
occupancy = sum(attempt durations) / (original workers × wall time)
reward = weighted mean of [
    quality(wall time, wall_ms), quality(task P95, p95_ms),
    quality(cost, cost_target), occupancy
]
```

Task P95 is the nearest-rank percentile over attempts in a graph, including retries. The scheduler measures busy worker slots against the original budget so lowering the cap cannot shrink the denominator. Occupancy includes blocked I/O. A slow call can increase it. Keep this weight small unless high occupancy is useful in its own right. This metric does not measure physical CPU or GPU utilization.

The default price is one unit per reported token and zero per request. Configure relative prices in the same units as the cost target. This is a usage proxy with a uniform token rate. Provider discounts, input/output price differences and hidden billing are outside the measure. Declare all paid role names in `metered`, including alternatives, and return a CallBraid Session. Session usage is counted even for undeclared roles. A plain value from an undeclared role is treated as local work. Missing required usage or ambiguous metered retries produce an unknown cost. If the cost weight is positive, this scores −1 with `unmetered` status. Inspect that status separately from task success.

## What the learner remembers

A discounted upper confidence bound (UCB) selects among profiles. It samples the baseline first, then unobserved profiles in order. At each completed round it discounts every arm's mass N and reward sum S by gamma, then adds one and the new reward to the selected arm. Subsequent choices maximize

```text
S / N + exploration × sqrt(log(1 + sum(all N)) / N)
```

Ties follow declaration order. The default gamma is 0.92 and exploration is 0.08. Decay happens per completed round. Small gamma gives recent feedback more weight and revisits older options more often. Even zero exploration samples all new options once. This is a weighted single-score policy. It does not enumerate a Pareto frontier or guarantee an optimal policy.

Use one scheduler per sequential stream. Within each graph the DAG still runs concurrently. Save `scheduler.snapshot()` as JSON and use `scheduler.restore(data)` with a compatible profile count. Only context digests, rounds, masses and sums are serialized. Restore from trusted storage. The context includes scope, stable task names and graph, role costs, worker manifests, limits, targets, guard settings, profile menu, weights and learner parameters. Input values, handler code, secrets and previous trace contents are excluded. Use a different scope when changing model behavior, input-size class, validation criteria or deployment. Repeatedly generating unique task names prevents reuse. Manage short-term [guard history](cluster.md) separately.

[Recorded trials and comparison](../benchmarks/ONLINE.md)
