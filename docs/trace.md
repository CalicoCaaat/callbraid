# Reading a CallBraid trace

Version 0.9 adds an optional `team.learning.risk` record. Before dispatch, `band` locates the remaining budget, `stats` gives each profile's sample count, posterior exceedance probability and empirical CVaR, `alerts` flags risk and `blocked` lists additional exclusions. After dispatch, `step` is the multiplier update rate and `all_in` includes the allocated `history` charge. Compare it with the original `gross` allowance. The nested budget ledger below covers online spend. See [risk semantics](risk.md).

In 0.8 an optional `team.learning.budget` describes the entire stream across buckets. The values `target`, `horizon`, `completed`, `spent` and `remaining` reflect the settled ledger. The selected profile's `bound`, future baseline cost `held`, `reserve` flag, `price`, lists of cost-`excluded` profiles and active `offline` priors describe the choice before dispatch. The updated multiplier is `next_price`. The contextual `decision.gate` still describes the exploration guard. See [budget semantics](budget.md).

A trace records one nonempty, fixed graph. All times are milliseconds relative to the start of execution. The order of the tools array is the scheduling tie-breaker. A recorded agent session can add an optional turns array linking model nodes to request usage. See [model loop accounting](model-loop.md). The example below models two independent reads and a join. One read fails once and retries.

```json
{
  "version": 1, "title": "Two reads", "workers": 2, "limits": {"db": 2},
  "tools": [
    {"name":"a", "pool":"db", "needs":[], "status":"ok",
     "attempts":[{"start":0,"end":10,"error":"TimeoutError","retry_ms":5},
                 {"start":15,"end":25,"error":null}]},
    {"name":"b", "pool":"db", "needs":[], "status":"ok",
     "attempts":[{"start":0,"end":12,"error":null}]},
    {"name":"merge", "pool":null, "needs":["a","b"], "status":"ok",
     "attempts":[{"start":26,"end":29,"error":null}]}
  ]
}
```

Here the recorded duration is 29 ms. The longest dependency chain runs through a and merge for 28 ms including backoff. Replay at two workers removes 1 ms of dispatch overhead. At one worker, b can start during a's backoff. That gives 10 + 12 + 10 + 3 = 35 ms, not 40 ms.

## Contract

Since 0.3, an optional `adaptive` object records `target_ms` (positive number or null) and an ordered `events` array. Events have a relative millisecond `at`, a new integer `limit` and one of `start`, `healthy`, `latency` or `overload`. The first event is at zero. The limit controls new admissions only. In-flight calls can temporarily exceed a reduced limit while they drain. The global hard ceiling is still `workers`. The adaptive chart shows recorded decisions, including the final decision even if no further tasks were admitted. Fixed-limit replay intentionally disables feedback. It cannot predict different service times under a different load.

* Labels are nonblank strings up to 160 characters. Names are unique. Each dependency must refer to a different node in a directed acyclic graph.
* Global and named pool limits are positive integers. Each tool consumes one worker, one slot in its optional primary pool, and any extra units in its optional `resources` map. Costs must be positive integers within the named hard limits. The primary pool cannot be repeated as an extra cost. Replay checks all budgets together.
* Attempts occupy half-open intervals [start, end). No overlap beyond limits is allowed. A retry requires a failed attempt with a nonnegative retry_ms. A final attempt omits that field.
* An error is a class name, or null on success. The final attempt determines status (ok or error). Any failed or skipped dependency forces status skipped and an empty attempts list.
* The CLI rejects malformed traces before replay. Use trusted, reasonably sized files. This implementation scans the graph at each scheduling event and is intended for small agent plans.

## How to interpret the report

**Recorded** spans use a monotonic clock from just before scheduling through the final attempt. Tool duration includes time suspended in I/O. Queue time excludes configured backoff but includes scheduling overhead. The read-only results mapping contains direct parents only. Treat the underlying values as shared.

**What if?** runs a discrete-event replay for 1 through min(16, number of tools) workers. Ready calls run in declaration order, skipping full pools. The replay reuses recorded attempt durations, backoffs and outcomes. It does not invoke tools. It assumes no extra scheduling overhead, no changed contention and no new failures. Estimates can be optimistic, especially against rate-limited APIs. The baseline is the same simulation with one worker.

**Dependency floor** sums each node's busy time and mandatory backoff along the longest path through executed nodes. It ignores queueing and pool contention. A tie shows one longest path. For failed runs the floor describes only the work that actually ran.

The report projects known fields into an offline page. Labels, pool names, exception types and topology remain visible. Inspect them before sharing. Do not distribute an unreviewed trace or arbitrary HTML.

## Contextual decisions in 0.7

An optional `team.learning.decision` records the pre-dispatch bucket, gate, eligible estimates (`points`), non-dominated profile labels (`front`), excluded labels (`blocked`), contributing source profiles (`priors`) and whether Pareto filtering was enabled. Points contain wall milliseconds, task P95 milliseconds, usage cost and occupied worker fraction in that order. Untried options without estimates have no point. The gate can be baseline, budget, rollback or open. The round and cumulative probe count are specific to this scope and bucket.

After execution, `breach` describes the selected outcome and `rejected` records whether the selected profile's prior has been disabled. The latter can remain true across multiple rounds. Raw token input size, pressure value and source label are not required for rendering. The report checks the front against the recorded points. State snapshots have their own version 2 schema. See [contextual scheduling](contextual.md).

## Online learning fields in 0.6

An optimized run adds `team.learning` with the profile name, round number, original worker budget, objective settings, reward and decision reason (`cold`, `explore` or `exploit`). The selected worker ceiling and pool limits stay in the ordinary execution fields. The status can be `ok`, `failed`, `invalid` or `unmetered`. The latter three receive −1. A rejected output makes the run invalid even if its individual task calls succeeded.

The record contains `wall_ms`, `p95_ms`, `utilization`, `requests`, `tokens` and `cost`. Unknown usage can be null. Wall time includes profile selection and scheduler preparation through graph return. It excludes the output predicate and learning update. The [benchmark](../benchmarks/ONLINE.md) also records a wider elapsed time. Reports validate the objective and score and hide the decision in what-if mode. State for resuming the learner lives in a separate snapshot. See [learning](learning.md).

## Worker and confidence fields in 0.5

New team traces include `team.recorded_at`, a Unix timestamp in seconds at export. Execution offsets remain monotonic milliseconds. Traces recorded before 0.5 have unknown age unless the caller supplies ages. Guarded runs add `team.confidence[pool]` with an initial score in [0, 1] and timestamped modes. A pool starts trusted or cautious and may alternate between fallback and recovered. The window reason `drift` records a reduction capped by the configured start. [Control rules and examples](cluster.md)

Distributed traces include `team.nodes`, a public map of worker names to slots, capacities and allowed roles. Each assigned attempt carries a `node` name. An unavailable attempt can have no node when all eligible workers have been excluded. Validation checks roles, aggregate resources, per-worker slots and resource overlaps. The worker count in the report counts assigned attempts including failures. What-if replay uses only aggregate budgets and recorded durations. It does not simulate placement, worker contention or link failures. Tokens used for worker authentication, socket addresses and task data are excluded. Review role and worker names before sharing.

## Team traces in 0.4

The optional `team` object extends version 1. Use a 0.4 or newer reader for weighted budgets and team runs. Each team row has an `agent` role label and a primary `pool`. Each attempt records `units`, the total occupancy of that primary pool after all admissions in that scheduler tick. This includes other active reservations and can exceed the cost of this particular task.

| Field | Meaning |
| --- | --- |
| `scope` | Caller-defined workload and environment label |
| `sources` | Count of prior traces with matching attempted work |
| `estimates_ms` | Median successful duration for each matched role |
| `windows` | Per-primary-pool target and time-stamped controller limits, empty under fixed scheduling |
| `usage` | Request counts and token totals from returned sessions by task, with null for unknown token totals |

Session answers, parent values, nested prompts and raw history stay out of the trace. Task, role and scope labels are public metadata. Recorded execution time begins after history processing. The [comparison runner](../benchmarks/TEAMS.md) measures a wider interval that includes processing history. What-if replay always uses static budgets and declaration order. It cannot reconstruct adaptive feedback or predicted priorities. See [team scheduling](teams.md) for matching rules and the weighted admission floor.
