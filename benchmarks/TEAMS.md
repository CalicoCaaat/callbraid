# CallBraid 0.4 vs 0.3

[Local runs](results/team-local/runs.csv) · [Live runs](results/team-live/runs.csv) · [Runner](teams.py) · [Interactive dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.4.0/team-comparison.html)

## Median end-to-end time in milliseconds

| Workload | v0.3 global | v0.4 fixed | v0.4 cold | v0.4 history | History vs v0.3 | Calibration total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mixed services | 337.83 | 466.72 | 300.71 | **200.16** | −40.8% | 955.07 |
| Long dependency chain | 560.74 | 466.03 | 477.08 | **309.68** | −44.8% | 1,314.03 |
| Shared memory | 432.82 | **338.34** | 370.07 | 400.56 | −7.5% | 1,021.67 |
| Stale history | 493.61 | 666.03 | **370.70** | 512.01 | +3.7% | 706.83 |
| DeepSeek Flash | 1,393.81 | — | — | **1,152.19** | −17.3% | 1,211.80 |

Five trials per local cell and three per live cell. The percentage uses the ratio of medians. Negative means faster. Timing wraps the executor, including history validation, prediction and scheduling. Inputs are already in memory. File I/O, report generation and earlier calibration runs are excluded. The calibration column sums the separate unscored runs. Acquiring history just for one job would cost more than the observed savings in every row.

The strongest gains came from starting long chains early and keeping fast work moving while a different pool slowed. The comparison between cold and history includes changes to both initial windows and queue order. It cannot attribute gains to either mechanism alone. History lost to cold by 8.2% with the shared memory constraint and by 38.1% after a capacity drop. With stale history, median per-run task P95 increased from 108.86 ms in v0.3 to 232.47 ms. Change scope or start cold after quota or deployment changes.

## Matched local experiment

The runner imports the scheduler from [v0.3.0 commit e30ec80](https://github.com/CalicoCaaat/callbraid/commit/e30ec803406af26e79a7b1f34526b1eb8c72826d) with git archive. All arms use the same handler logic, task graph, eight workers, service cap six and CPU cap four. v0.3 has one adaptive global window starting at two. v0.4 fixed uses hard caps, cold starts each primary pool at two, and history uses the [prediction policy](../docs/teams.md). Local adaptive controllers share a 55 ms latency target.

Each graph has 18 fetches, 12 parses and a final join that checks the parent count. A seeded sleep takes 16–24 ms. Fetches add 50 ms for each excess in-flight request at handler entry. CPU, memory and network demand are simulated. These are scheduler measurements on one Windows machine, not physical hardware throughput estimates.

- **Mixed** slows the fetch service above three in flight.
- **Pipeline** adds a seven-step review chain with another 22 ms per step. Service capacity is six.
- **Weighted** uses five shared memory units. Fetch costs two, other tasks one. v0.3 enforces the same budget through a condition inside the handler, so its task durations include that wait. v0.4 reserves before dispatch. Prefer end-to-end time for this comparison.
- **Drift** drops service capacity from six during calibration to two during scoring, with unchanged declared caps.

Calibration uses three fixed runs per workload with service caps 2, 3 and 6 and seeds 4400–4402. Each history trial gets those same prior traces. No scored sample is fed back into later trials. Local repetitions use seeds 8100–8104 and shuffle policy order with seeds 1123–1127. The CSV records the execution slot. An exploratory pilot informed the target and implementation before these runs. Small samples, timer granularity and workload design limit generalization.

## Live inventory handoff

Each run uses four independent DeepSeek Flash conversations via the `deepseek-flash` alias. North, South and Holds return 19, 11 and 6. The planner receives those three totals and computes 24. All four answers were checked on all seven runs. Both arms use the same prompts, client, ceiling of three, and no latency target. v0.3 peaked at two, while history started at three after one separate calibration run. v0.3 went first in rounds one and three. This tests real model latency on a small arithmetic graph. It does not measure reasoning quality or isolate history from a higher starting limit.

| Round | v0.3 ms | v0.4 history ms |
| --- | ---: | ---: |
| 1 | 1,393.81 | 952.88 |
| 2 | 1,389.64 | 1,152.19 |
| 3 | 1,507.55 | 1,401.90 |

The median per-run task P95 rose from 593.26 to 657.63 ms. With four tasks the nearest-rank P95 is just the slowest task. Parallel overlap can improve wall time even when that task slows down. Model and network latency vary. Three pairs do not establish a stable speedup. The experiment used 28 requests and 812 reported tokens including calibration. The CSV contains timings and counts only.

## Reproduce

Run from a full checkout with Python 3.11+ and the v0.3.0 commit available locally. Choose fresh output directories for new trials.

```sh
python -m benchmarks.dashboard --teams
python -m benchmarks.teams --out benchmarks/results/team-local --summary
python -m benchmarks.teams --out benchmarks/results/team-live --summary
python -m benchmarks.teams --out out/repeat
python -m benchmarks.dashboard --teams --local out/repeat/runs.csv --output out/repeat.html
```

These commands work offline. The last one combines your local runs with the recorded live samples. To repeat the paid comparison, the following separate command makes 28 requests on a complete run. Use a key file outside the checkout. Supply the resulting CSV to the dashboard with `--live out/paid/runs.csv`.

```sh
python -m benchmarks.teams --out out/paid --live-key-file /path/to/key.txt
```

The first scored history traces for [drift](../examples/team-drift.json) and [live inventory](../examples/team-live.json) can also be opened with `python -m callbraid report`.
