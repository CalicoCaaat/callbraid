# Build a team

A task names a specialist and the direct predecessors whose outputs it may read. This example gives two independent readers separate inputs, a shared memory budget and one downstream reviewer.

```python
import asyncio
from callbraid import Predictive, Specialist, Task, run_team


async def read(name, parents):
    await asyncio.sleep(0.01)
    return {"east": 7, "west": 5}[name]


async def review(name, parents):
    return sum(parents.values())


async def main():
    jobs = [Task("east", "reader"), Task("west", "reader"),
            Task("total", "reviewer", ("east", "west"))]
    roles = [Specialist("reader", read, "api", {"ram": 2}),
             Specialist("reviewer", review, "cpu", {"ram": 1})]
    options = dict(capacities={"api": 3, "cpu": 1, "ram": 4},
                   scope="inventory-v1", workers=3)
    first = await run_team(jobs, roles, policy=Predictive(), **options)
    policy = Predictive(history=[first.trace], targets_ms={"api": 100})
    second = await run_team(jobs, roles, policy=policy, **options)
    assert second.ok and second.values["total"] == 12
    print(second.trace["team"])


asyncio.run(main())
```

A handler can return any Python value or a CallBraid `Session`. A successful session passes its answer to children. An unfinished session fails the task. For example, the [inventory demo](../callbraid/crew_demo.py) creates a new model conversation per role. Each handler checks its own integer before returning. Parents are exposed through a read-only mapping, but mutable values are shared by reference. Use trusted handlers and pass small immutable results. A failing branch skips its descendants while independent work continues.

## Choosing a policy

- Omit the policy for static budgets and declaration order. This can win when the budget already matches the workload.
- Use `Predictive()` to start each primary pool at two slots, capped by capacity. Add a latency target per service when there is a meaningful deadline. Overload and timeout feedback work without a target. Two slow saturated samples can cut a window with a target. Healthy saturated pools gradually grow.
- Pass earlier traces, oldest first, for recurring workloads. The last `lookback` entries (default three) are considered. A matching scope, role, primary pool and resource costs are required. Set a new scope when changing provider, deployment, task mix or quota. For age weighting and drift detection, enable [confidence-aware prediction](cluster.md).

For each pool, the predictor groups historical attempts by occupied units at admission. It starts at the highest level within capacity with at least two observations and at least 75% successful attempts within the current target. Without a target, success alone counts. With insufficient evidence it uses the configured start. A higher level with at least two observations below that success threshold delays the next upward probe.

The median successful duration per role estimates task cost. Missing roles use the median of available role estimates. A reverse pass through the graph adds the maximum downstream cost to each task's cost. Ready tasks with larger totals go first, with declaration order breaking ties. Without usable duration history the scheduler keeps declaration order. This simple estimator cannot distinguish input sizes within one role.

Each admission reserves a worker and all named units together. A blocked task can be bypassed. Completion, failure or retry backoff frees all its units. When a primary pool is also a weighted secondary resource, its effective admission budget is at least the largest single demand so that a task can run alone. Only primary calls feed that pool's controller. Model calls inside a role share its outer reservation. For independent limits on nested tools, configure their executor separately.

Budgets describe cooperative use within one run. Queueing a GPU slot does not allocate a device, isolate processes, or meter physical memory. Handlers must implement the actual work and release external resources on cancellation.

## Recorded and live runs

```sh
python -m callbraid report examples/team-live.json -o out/team-live.html
python -m callbraid report examples/team-drift.json -o out/team-drift.html
```

These commands are offline. The optional command below makes four paid DeepSeek requests on a successful run. Keep the key file outside the repository. Use separate outputs for each run and inspect labels before sharing a trace.

```sh
python -m callbraid team --live --key-file /path/to/key.txt --out out/paid
```

See the [trace format](trace.md) and [controlled comparison](../benchmarks/TEAMS.md).
