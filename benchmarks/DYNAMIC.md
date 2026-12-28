# CallBraid 0.5 vs 0.4 under changing capacity

[Local CSV](results/dynamic-local/runs.csv) · [DeepSeek CSV](results/dynamic-live/runs.csv) · [Runner](dynamic.py) · [Offline dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.5.0/dynamic-comparison.html) · [Scheduling rules](../docs/cluster.md)

## Results

Medians in milliseconds. The change is the ratio of v0.5 to v0.4 median wall time minus one. Negative means faster. P95 is the median of each run's nearest-rank task P95.

| Workload | v0.4 wall | v0.5 wall | Change | v0.4 P95 | v0.5 P95 | Calibration total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Stable | 200.6 | 198.9 | −0.8% | 32.0 | 30.9 | 417.5 |
| Old history and reduced capacity | 1031.3 | 1079.7 | +4.7% | 211.1 | 84.5 | 432.9 |
| Unexpected capacity drop | 1029.5 | 1004.3 | −2.5% | 202.2 | 179.8 | 425.5 |
| Drop then recovery | 562.0 | 536.7 | −4.5% | 213.6 | 182.2 | 412.5 |
| Uneven work across two processes | 400.2 | 319.4 | −20.2% | 130.0 | 68.6 | 683.9 |
| Live DeepSeek Flash | 914.2 | 1076.9 | +17.8% | 491.3 | 643.3 | 1940.6 |

**Tail latency and throughput can diverge.** With old history, task P95 fell 60.0% and the median count above 55 ms fell from 23 to 8. The conservative window took 4.7% longer to finish all tasks. With fresh but misleading history, the count fell from 22 to 11. In the recovery workload it fell from 10 to 6. Small timing differences should be treated cautiously.

**Placement depends on the workload.** The uneven two-process test intentionally lines up slow jobs with round-robin placement. The gain is specific to this imbalance. No physical multi-machine speedup was measured. The real model experiment had pinned roles and no fallback events. In that run the guard had little opportunity to help. v0.5 was slower in two of the three pairs. No claim of a stable effect follows from this sample.

## Protocol

The runner imports [v0.4.0 commit bbbf735](https://github.com/CalicoCaaat/callbraid/commit/bbbf735c544a3ee66f492c2f4c411cf0a1e52559) from a local Git archive. For every scenario it supplies both schedulers with the same two fixed-policy calibration traces. These runs are recorded as repeat 0. No scored trace is used for training. Five local pairs per scenario and three live pairs give 56 scored runs plus 12 calibration runs. v0.4 is first in odd rounds and second in even rounds. All scored graphs and joins were verified. Timings wrap the executor and include history processing, dispatch and result transfer. Calibration, process startup, static route construction, trace analysis and file I/O are outside the timer.

### Single-process capacity tests

Each graph runs 48 fetch tasks with seeded delays of 16–24 ms and a final sum. The hard limit is six and the API latency target is 55 ms. Each fetch pays 50 ms per excess active request at handler entry. Calibration runs at capacity six with seeds 5201 and 5202. Each scored pair shares a seed in 9301–9305. Ages are controlled inputs, not elapsed waiting time. The half-life is one hour. A development pilot used separate seeds and motivated checking outstanding calls before their replies. An incomplete run exposed a trace ordering bug before the full matrix was rerun. This is an engineering comparison, not a preregistered study.

| Scenario | Calibration ages | Service capacity during scoring |
| --- | --- | --- |
| stable | 60 s and 30 s | Six throughout |
| aged | Five and four hours | Two throughout |
| surprise | 60 s and 30 s | Two throughout |
| rebound | 60 s and 30 s | Six, then two for admissions 13–26, then six |

In the [first v0.5 rebound trace](../examples/dynamic-recovery.json) the API pool began trusted, entered fallback at 94.9 ms and resumed probing at 325.2 ms. The capacity shift follows admission count, so wall-clock transition times can differ between policies.

### Worker experiments

Two Python processes on one Windows computer use loopback TCP and identical registered handlers for both versions. v0.4 has no worker API, so an adapter assigns eligible tasks round-robin and uses per-worker semaphores. Its task times include waiting for those semaphores. v0.5 performs placement before admission. Wall time is the preferred comparison. The same two fresh calibration traces and no explicit latency target are used for each pair.

- **Skew** runs 24 independent reads alternating 60 ms and 20 ms, then sums them on East. Each worker offers two slots, two CPU units and four memory units. Reads reserve one CPU and two memory units. The merge reserves one of each. The v0.4 adapter sends even reads to West and odd reads to East. The v0.5 scheduler assigns the next read to an available worker. [Recorded trace](../examples/cluster-skew.json)
- **Flash** runs four independent model conversations through the `deepseek-flash` alias. West computes North and Holds. East computes South and Planner. Both versions run the same role mapping, concurrency cap of three and prompts. All eight runs verified 19, 11, 6 and 24. P95 here is simply the slowest of four calls. Two calibration runs and six scored runs consumed 32 requests and 928 reported tokens. [Recorded trace](../examples/cluster-live.json)

| Live round | v0.4 ms | v0.5 ms |
| --- | ---: | ---: |
| 1 | 914.178 | 1083.951 |
| 2 | 798.910 | 1076.895 |
| 3 | 1117.138 | 902.951 |

Connection refusal, lost replies, invalid tokens and concurrent admission are tested separately in [offline tests](../tests/test_dynamic.py). The timing table contains successful runs only. It makes no availability or failure-rate claim.

## Reproduce

Use a full Git checkout with the baseline commit available and Python 3.11 or newer. Pick a fresh directory for each new experiment. The following commands use recorded data or synthetic tasks only.

```sh
python -m benchmarks.dashboard --dynamic
python -m benchmarks.dynamic --out benchmarks/results/dynamic-local --summary
python -m benchmarks.dynamic --out benchmarks/results/dynamic-live --summary
python -m benchmarks.dynamic --out out/repeat05
python -m benchmarks.dashboard --dynamic --local out/repeat05/runs.csv --output out/repeat05.html
```

The last command combines new local runs with recorded model timings. To repeat the paid experiment, supply a key file outside the checkout. A complete run sends 32 model requests. Use `--live out/paid05/runs.csv` with the dashboard to display the new measurements.

```sh
python -m benchmarks.dynamic --out out/paid05 --live-key-file /path/to/key.txt
```
