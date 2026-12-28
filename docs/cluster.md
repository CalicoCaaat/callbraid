# Guarded prediction and worker placement

## Run the examples

From a full checkout with Python 3.11+, run a coordinator and two isolated local workers with one command. No model account is needed.

```sh
python -m callbraid cluster --out out/one
python -m callbraid cluster --history out/one/trace.json --out out/two
python -m callbraid cluster --history out/one/trace.json --history out/two/trace.json --out out/three
```

Open **out/three/report.html** and select a task to see where it ran. West runs North and Holds. East runs South and Planner. The planner gets just the three totals. Small samples can remain cautious. For a trace with a visible fallback and recovery, run the following command.

```sh
python -m callbraid report examples/dynamic-recovery.json -o out/recovery.html
```

## Configure history

The guard works on a single machine too. Pass `--guard` to `callbraid team`, or use this policy with the [team API](teams.md).

```python
from callbraid import Confidence, Predictive

policy = Predictive(
    history=[older.trace, newer.trace],
    start=2,
    targets_ms={"api": 55},
    confidence=Confidence(half_life=3600, threshold=0.6, recovery=4),
)
```

Use stable role names and a scope specific to your workload and deployment. Keep different providers and materially different worker topologies in separate scopes. Supply trusted traces oldest first. The final three are considered by default. Scope, role, pool and all resource costs must match. Equal trace copies count once. Unknown or future timestamps have zero weight. Use `Confidence(ages=(120, 30))` for explicit ages in seconds in the same order as the history list, including older 0.4 traces.

### How the score works

Each observation gets weight `w = 2 ** (-age / half_life)`. For each primary pool and observed occupancy, compute the weighted healthy fraction H. A healthy attempt succeeded and met the optional latency target. M sums attempt weights. R sums one weight per contributing trace at that occupancy.

```text
score = H × min(1, M / 4) × min(1, R / 2)   if H ≥ 0.75
score = 0                                  otherwise
```

Select the largest occupancy within capacity whose score meets the threshold. With default settings, one run alone cannot qualify. A cautious pool starts at the configured start, bounded by the hard cap. Its displayed score describes its best evidence. Trusted pools use the selected score and age-weighted median successful role durations for critical-path ordering. The score is a scheduling heuristic, not a calibrated probability.

### Detecting drift

A configured target sets a wake-up time from admission. If a current-generation call is still outstanding at the target, reduce the window even before receiving its result. An explicit overload or timeout also triggers fallback. Without an explicit target, trusted roles use the larger of 5 ms and 2.5 times their estimated duration on completion. Two consecutive slow samples or one at least 1.5 times that threshold trigger fallback. Without an estimate or target, latency alone cannot trigger it.

During fallback the pool halves its window, bounded below by one and above by the configured start. Existing work drains. Older admissions no longer vote on recovery. Predictions for that pool are temporarily removed from queue ordering. After four consecutive fresh healthy completions by default, restore eligibility and resume additive probing. The minimum admission floor for indivisible weighted demands still applies. A smaller window can improve tail latency while increasing total time. [Measurements](../benchmarks/DYNAMIC.md)

## Run across machines

Install the same checkout on three trusted hosts. Run the commands from the repository root. The [example](../examples/fleet.py) uses only synthetic inventory and requires no provider key. Provision two distinct random secrets, for example generated with `secrets.token_hex(32)`, using your usual secret store. Set `CALLBRAID_WEST_TOKEN` on West and the coordinator, and `CALLBRAID_EAST_TOKEN` on East and the coordinator. Never use a model API key as a worker token.

1. On West, run `python -m examples.fleet west`. It listens on 127.0.0.1 port 9131.
2. On East, run `python -m examples.fleet east`. It listens on 127.0.0.1 port 9132.
3. On the coordinator, replace the host aliases below with your configured SSH hosts. Verify each host identity and keep both tunnels running in separate terminals.
4. In another coordinator terminal, run the last command and open **out/fleet/report.html**. Stop the worker and tunnel processes after the experiment.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:9131:127.0.0.1:9131 west-host
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:9132:127.0.0.1:9132 east-host
python -m examples.fleet run
```

For a one-host integration check, run both worker commands on that host and skip the tunnels. Worker sockets use plain JSON on loopback. Keep them private and use authenticated SSH for transport between hosts. Only deploy on trusted machines with trusted handlers. There is no built-in TLS, process sandbox, worker discovery or durable job store.

### Custom workers

Register the same specialist costs on both ends. A worker starts with `server = await serve(node, roles)`. Keep the server running with `async with server` and `await server.serve_forever()`. On the coordinator pass a list of `Node` objects to `run_team(..., nodes=nodes)`. The port identifies the local endpoint or forwarded tunnel. Each node has a unique public name, a slot count, a capacity mapping, allowed role names and a private token. The coordinator sends the task name, role, JSON parent values and request metadata. Handlers already exist on the worker. Python code is never shipped. Each request and response must fit in 1 MiB. Return JSON values or a successful Session. Keep external credentials local to workers.

Placement checks global caps first, then eligible roles, slots and each node's remaining budget. Among nodes that fit, it chooses the lowest maximum utilization across slots and requested resources. Declaration order breaks ties. A busy resource can be bypassed. Workers independently enforce configured demand and reject excess work. These are logical reservations. Hardware allocation and cleanup are the handler's responsibility.

### Failures

| Event | Result |
| --- | --- |
| No declared worker can ever fit a task | Reject the graph before execution |
| Connection failure before dispatch or an explicit busy reply | Mark the worker unavailable for this run. A task with retries remaining can use a different eligible node |
| Response missing, invalid or timed out after dispatch | Record `OutcomeUnknown`, exclude the worker and do not retry that task |
| Handler fails | Record `RemoteError` and skip dependent tasks |

A disconnected caller cannot assume the remote operation stopped. Reconcile unknown outcomes in your application before manually resubmitting side effects. Request IDs correlate responses within a connection. They do not provide durable deduplication or exactly-once delivery.
