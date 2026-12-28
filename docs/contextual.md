# Contextual scheduling, exploration limits and transfer

Use a contextual scheduler when the same graph recurs under conditions you can measure **before** dispatch. Keep using [OnlineScheduler](learning.md) when you have no useful context. The v0.6 API remains available.

## Try a transfer offline

```sh
python -m callbraid context --scope source --rounds 12 --out out/source
python -m callbraid context --scope target --rounds 12 --resume out/source/state.json --transfer-from source --out out/target
```

The demo simulates short requests alternating between two pressure levels. The target gets new local statistics. Only compatible observations from the named source can influence its estimates. Inspect **out/target/report.html** for the last decision, **rounds.json** for the whole sequence and **state.json** for resumable statistics. The CLI defaults to balanced weights and a 40% probe share. Set `--probe-share 0` for a fresh baseline-only run, or select `--priority speed` or `budget`. Resuming restores bandit state. It restarts the simulated workload and the short rolling pool history.

## Python example

```python
import asyncio
from callbraid import (
    Context, ContextualScheduler, Guardrails, Objective, Profile, Specialist, Task
)


async def main():
    async def read(name, parents):
        await asyncio.sleep(.01)
        return int(name)

    async def combine(name, parents):
        return sum(parents.values())

    jobs = [Task(str(i), "read") for i in range(4)]
    jobs += [Task("sum", "merge", ("0", "1", "2", "3"))]
    roles = [Specialist("read", read, "api"), Specialist("merge", combine, "cpu")]
    scheduler = ContextualScheduler(
        [Profile("default"), Profile("paced", limits={"api": 2})],
        objective=Objective(wall=.5, tail=.4, cost=0, utilization=.1),
        guardrails=Guardrails(probe_share=.4, max_slowdown=2, max_p95_ms=80),
    )
    for scope, source in [("source", None), ("target", "source")]:
        for pressure in [.1, .8] * 4:
            result = await scheduler.run(
                jobs, roles, scope=scope, workers=4, capacities={"api": 4, "cpu": 1},
                context=Context(input_tokens=256, pressure=pressure, transfer_from=source),
                verify=lambda values: values["sum"] == 6,
            )
            assert result.ok
            learning = result.trace["team"]["learning"]
            print(scope, learning["profile"], learning["decision"]["front"])


asyncio.run(main())
```

Use your own input estimate and a pressure signal scaled to [0, 1], for example an observed fraction of occupied service slots. Never pass a result measured after the run as a selection feature. This example supplies illustrative values. The scheduler does not poll providers. Input estimates at or above 1024 tokens are long. Pressure at or above 0.5 is busy. Together they define four buckets. Omitted context selects short and quiet. Each bucket has separate rounds, statistics and exploration counts. Small buckets may collect little evidence.

## Decision order

1. Validate all profiles against the graph and hard resource limits, including optional [worker manifests](cluster.md). Profile zero is the caller-approved fallback. Changes in the graph, named roles, limits, objective, learner parameters or scope select different statistics.
2. Combine discounted local estimates with compatible source observations. Apply the risk checks to alternatives.
3. Compute the empirical Pareto frontier over eligible profiles with estimates. Exclude a profile when another has no higher wall time, task P95 or cost and no lower occupancy, with at least one strict improvement. Ties remain. Unmeasured profiles can still be probed. A noisy estimate can hide a good option.
4. Rank survivors by discounted UCB using the [v0.6 reward](learning.md). A new bucket always starts at baseline. An unobserved candidate without a prior has priority for exploration. A higher uncertainty bonus can also trigger a probe.
5. Apply the exploration budget and any rollback. A non-baseline choice other than the best locally successful eligible option is a probe. With a fixed share, cumulative probes cannot exceed `floor(share × bucket_round)` from a fresh start. A blocked probe uses the best locally supported option or the baseline. Returning to baseline does not consume a probe. Gate and rollback decisions take precedence over Pareto ranking.
6. Execute just the chosen graph, check outputs and metering, and update from the result. A failed or invalid run triggers a breach. Missing cost also prevents a valid four-dimensional observation. Existing execution-time drift controls continue to operate inside the graph.

## Safety boundaries

Python defaults are a 35% probe share, a maximum estimated slowdown of 1.8 times the local baseline mean, no absolute P95 or cost threshold and a cooldown of four following bucket rounds. Use `max_p95_ms` and `max_cost` to add limits. Cost uses the objective's units. The baseline must be independently acceptable.

A measured violation on an alternative forces the next decision in that bucket back to baseline and temporarily excludes the offending option. After cooldown it can be retried as a budgeted probe. It must succeed to regain ordinary eligibility. A previously unmeasured option may be slow or expensive on its first attempt. These checks limit exploration frequency and react to observations. They do not enforce an invoice ceiling, guarantee an SLA, stop an active call or undo side effects. Keep provider spending limits, timeouts and idempotency controls in place.

## Transfer between related scopes

Transfer is opt-in. Set `Context(transfer_from="source")` on each target call. It reads matching statistics under a different scope. Include the same profile definitions, graph, capacities, reward settings and learner parameters. Choose a new scope for a new provider or task contract. A changed implementation cannot be detected from a role name. The source and target never share target outcomes automatically.

Source evidence is a weak prior on each profile's reward and four metrics. Its mass is capped at one effective observation, multiplied by `0.5 ** local_profile_visits` and `0.9 ** previous_bucket_rounds`. Mass below .01 is dropped. Source options with non-negligible failed evidence or a pending cooldown marker are ignored. A target breach or a reward more than .15 below the source mean permanently rejects that prior for the profile in this target bucket. Rejection does not erase the source. Negative transfer is still possible before a mismatch is observed.

Use `snapshot()` and `restore()` to persist version 2 state. Store it locally and restore only trusted JSON. It contains context digests and numerical sufficient statistics, without handler inputs, outputs, secrets or trace history. v0.6 snapshots lack per-objective evidence and require the v0.6 learner. Guard settings and ablation switches can change across restores. Start a new scope for a new risk policy to avoid inheriting earlier probe counts or cooldowns.

## Inspect the frontier

```python
from callbraid import pareto_front

points = {"quick": (40, 20, 100, .8), "cheap": (80, 30, 30, .7),
          "slower": (60, 25, 100, .7)}
assert pareto_front(points) == ["quick", "cheap"]
```

The tuple contains wall milliseconds, P95 milliseconds, cost units and occupied worker fraction. The standalone trace displays pre-dispatch profile estimates. The comparison dashboard computes a separate frontier across mean policy outcomes. Neither guarantees a population-optimal frontier. Worker occupancy includes I/O wait.

For controlled experiments only, set `use_context=False`, `guardrails=None`, `use_transfer=False` or `use_pareto=False` to remove a single mechanism. Pooling context also aggregates source evidence across buckets if no pooled source exists. [Compare the recorded ablations](../benchmarks/CONTEXT.md).
