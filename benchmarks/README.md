# CallBraid 0.3 · Adaptive concurrency experiments

Latest comparison · [v0.7 vs v0.6 with four leave-one-out ablations](CONTEXT.md).

For team scheduling, see [v0.6 online learning](ONLINE.md), [v0.5 vs v0.4 under changing capacity](DYNAMIC.md) and [v0.4 vs v0.3 with matched workloads](TEAMS.md).

[Local data](results/local/runs.csv) · [Live data](results/live/runs.csv) · [Exploratory pilot](results/pilot/runs.csv) · [Offline dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.3.0/comparison.html)

## When to use it

Use a fixed limit for a small batch with known capacity. Try feedback for a stream of comparable tools when slowdowns or overload matter. In these measurements, adaptive helped against an aggressive fixed limit under contention and lost against the best fixed setting chosen after the fact. The conventional additive increase / multiplicative decrease (AIMD) controller is a heuristic. It does not estimate a globally optimal setting.

```python
from callbraid import Adaptive, run


async def schedule(tools):
    return await run(
        tools, workers=8, limits={"search": 3}, adaptive=Adaptive(start=2, target_ms=50)
    )
```

The same keyword works on dispatch() and agent(). The policy configuration is immutable. Each top-level call starts fresh. Within an agent session the controller survives model turns. A tool may raise callbraid.Overloaded on a provider throttle. It subclasses ConnectionError and is retryable under Tool's default exception list **only if retries were explicitly enabled**. A retry is a new attempt. Model HTTP errors are handled separately.

### Control rules

1. Start at min(start, workers), by default min(2, workers). Respect the fixed worker ceiling, declared dependencies and per-pool limits. The current global limit applies only to new tool attempts.
2. A scheduling tick tags new attempts with whether the available global window filled after admission. For successful, saturated samples at the current window size, increase by one after a window's worth of consecutive healthy completions.
3. A timeout or Overloaded immediately halves the window, rounded down with a minimum of 1. If target_ms is configured, two consecutive eligible successes slower than the target also trigger a cut. A normal error interrupts a streak. A single slow sample interrupts growth. No latency threshold is assumed by default.
4. Ignore feedback from attempts admitted before the last cut. In-flight work drains normally. Require four windows of healthy samples to probe the last congested size again. The trace records the new limit, time and reason whenever the limit changes.
5. A change after a batch ends may only affect a future turn. Limit changes do not imply achieved parallelism. Model requests, tool queueing and retry backoff are excluded from the latency signal.

There is one global adaptive window. Unrelated services can therefore slow each other down. Per-pool caps still apply. Pick a latency target for comparable work. The controller does not detect an arbitrary HTTP status inside a normal return value, enforce requests per second or prevent duplicate side effects.

## Results

### Local wall-clock trials

Median elapsed milliseconds across five repetitions of each policy and scenario. Each row of the CSV is an actual execution of the asyncio scheduler. Tool delays are synthetic. Fixed 4 is the library default.

| Policy | Open | Limited | Capacity shift |
|---|---:|---:|---:|
| Fixed 1 | 1496 | 1496 | 1500 |
| Fixed 2 | 745 | 747 | 737 |
| Fixed 3 | 497 | **491** | **704** |
| Fixed 4 | 373 | 569 | 869 |
| Fixed 5 | 308 | 1020 | 951 |
| Fixed 6 | 247 | 1292 | 1002 |
| Fixed 7 | 219 | 1564 | 1104 |
| Fixed 8 | **184** | 1653 | 1138 |
| Adaptive | 277 | 658 | 814 |

Relative to fixed 4, adaptive reduced median elapsed time by 25.9% in open and 6.3% in shift, and increased it by 15.6% in limited. Its median per-run P95 also increased under stable contention (131 vs 86 ms) and shifting capacity (173 vs 146 ms). A lower makespan can coexist with worse individual latencies. Across all 15 local runs per policy with equal scenario weighting, mean time was 582 ms adaptive, 602 ms fixed 4 and 564 ms fixed 3. The latter is a useful single fixed baseline, selected after measuring the sweep.

### DeepSeek Flash check

Nine live sessions used the deepseek-flash alias with thinking disabled. All returned the verified total 23 from three simulated stock lookups. Each session sent two model requests. All 18 requests together used 8,181 tokens. One separate design review is excluded. The tools were local, with 120 ms requested sleeps. The three strategies were rotated through the three positions in each repetition. Each started fresh. The adaptive run started at one with a ceiling of three and no latency target. Its observed peak was two because only two tasks remained after the first completion.

| Strategy | Median elapsed | Median tool span | Median model time | Elapsed range |
|---|---:|---:|---:|---:|
| Fixed 1 | 2116 ms | 390 ms | 1721 ms | 1586–2595 ms |
| Fixed 3 | 1389 ms | 128 ms | 1254 ms | 1351–1411 ms |
| Adaptive | 1637 ms | 251 ms | 1385 ms | 1317–2466 ms |

Column medians need not add up. Three repetitions are descriptive only. The model and network time varies enough that the total-time difference cannot be attributed to scheduling alone. The tool span includes all time between the first tool starting and the last ending.

## Reproduce

Use Python 3.11+ from the checkout. The recorded trial environment was Windows x64 with Python 3.11.4. Browser reports and CSV summaries need no API access.

```sh
python -m benchmarks.dashboard
python -m benchmarks.compare --summary --out benchmarks/results/local
python -m benchmarks.compare --summary --out benchmarks/results/live
python -m callbraid report examples/adaptive-trace.json -o out/adaptive-report.html
python -m callbraid report examples/adaptive-live.json -o out/adaptive-live.html
```

To run fresh local trials, choose an unused output directory. On this machine the full sweep took about two minutes.

```sh
python -m benchmarks.compare --out out/local-trials --repeats 5
```

The live experiment below incurs API charges. The default is three repetitions with three sessions each. Each session allows four model requests at most. Keep the single-line key file outside the checkout. No CI job invokes the live API.

```sh
python -m benchmarks.compare --out out/live-trials --live-key-file ../my-deepseek-key.txt --repeats 3
python -m benchmarks.dashboard --local out/local-trials/runs.csv --live out/live-trials/runs.csv
```

### Workload and audit details

- All 48 local tools are ready at the start. Each has a base sleep drawn uniformly from 18 through 26 ms using seed 9103 plus the zero-based repetition index. The same delay vector is used across policies within each repetition. Run order is shuffled with a scenario-specific seed. Trials are sequential.
- At admission, let n include the entering call. Its requested sleep increases by 55 ms times max(0, n − capacity). Open has capacity 8. Limited has capacity 3. Shift has capacity 8 for calls 1–12, 2 for 13–36 and 8 for 37–48. The switch follows work progress, not wall-clock time. The controller never sees capacity. Calls that already started keep their delay.
- The adaptive configuration is identical across the three local scenarios. It starts at 2 with ceiling 8 and a 50 ms target. The target sits between nominal and penalized delays. Other service curves, timer granularity, machine load or target choices may change results.
- P95 uses the nearest rank among tool attempts in each run, followed by the median across repetitions. The dashboard shows individual runs as dots. Percent changes use unrounded medians. The fixed-limit replay in the trace viewer holds durations constant and cannot reproduce these load-dependent effects.
- A separate exploratory run used seed 7301 and an earlier two-full-window decrease trigger. It exposed slow response to capacity drops. The published policy uses two consecutive slow completions and delays another probe. The pilot CSV documents this tuning step and is excluded from the main comparison. The workload shapes were reused, so this is not a blind generalization test.
