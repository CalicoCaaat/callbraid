# Online scheduling against v0.5.0

[Local CSV](results/online-local/runs.csv) · [Live CSV](results/online-live/runs.csv) · [Runner](online.py) · [Scoring and API](../docs/learning.md) · [Offline dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.6.0/online-comparison.html)

## Results including cold starts and exploration

Each cell shows the **mean over all rounds** for the v0.5 default followed by the v0.6 learner. The P95 column averages the nearest-rank P95 from each graph. Occupancy includes I/O waits and uses the original worker budget. The live row uses reported model usage. Other rows use simulated usage.

| Scenario | Wall ms | Task P95 ms | Tokens | Requests | Occupancy | Reward |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Speed | 42.2 → 61.6 | 24.3 → 29.6 | 1920 → 1710 | 12 → 11.25 | 95.2% → 86.7% | .6825 → .6260 |
| Budget | 43.0 → 100.2 | 24.5 → 47.4 | 1920 → 485 | 12 → 6.88 | 95.2% → 90.5% | .4175 → .6479 |
| Limited capacity | 241.3 → 175.0 | 148.3 → 70.4 | 1920 → 1710 | 12 → 11.25 | 51.3% → 39.1% | .2996 → .4165 |
| Capacity drop | 152.9 → 159.4 | 95.9 → 85.9 | 1920 → 1465 | 12 → 10.38 | 75.0% → 68.7% | .4536 → .4682 |
| DeepSeek Flash | 1057.3 → 1166.2 | 615.8 → 642.8 | 116 → 68.5 | 4 → 4 | 65.8% → 62.7% | .4809 → .5629 |

Under persistent congestion, average wall time fell 27.5% and task P95 fell 52.5%. Under a cost-heavy objective the learner chose economy in 41 of 48 rounds, reducing simulated tokens by 74.7% and cost units by 71.2% while increasing wall time by 133.1%. With the same healthy workload and a speed-heavy objective, the learner picked default 37 times. Exploring alternatives raised mean wall time by 45.8%. The changing-capacity workload improved mean reward by 3.2% while raising wall time by 4.3%.

### What if we already know which profile to use?

The other fixed choices run through v0.5 as separate controls. Higher reward is better **within a row**. A fixed option still has the v0.5 adaptive pool controller. Only the execution profile stays fixed.

| Scenario | Default | Two-slot cap | Economy or brief | Online | Online minus default by sequence |
| --- | ---: | ---: | ---: | ---: | --- |
| Speed | **.6825** | .4426 | .5249 | .6260 | −.0344, −.0753, −.0597 |
| Budget | .4175 | .3521 | **.6912** | .6479 | +.2377, +.2379, +.2156 |
| Limited capacity | .2996 | **.4408** | .3347 | .4165 | +.1046, +.1170, +.1291 |
| Capacity drop | .4536 | .4437 | .4547 | **.4682** | +.0288, +.0117, +.0033 |
| DeepSeek Flash | .4809 | — | **.5888** | .5629 | +.0820 |

The online learner beat the best fixed mean only in the changing-capacity scenario. A known good profile avoids exploration. The individual rounds in a stream are dependent. Three local sequences and one live sequence are descriptive evidence. They do not establish statistical significance or generalization.

## Protocol

The runner loads the exact [v0.5.0 scheduler](https://github.com/CalicoCaaat/callbraid/commit/04760c5e0c801f772dae1ba633a509ef47380efc) from Git. Each control and the learner receive their own last three completed traces. Both versions use v0.5-style confidence guards. No warm-up rounds are discarded, no counterfactual rewards are used, and the learner never reads the fixed controls' outcomes. The CSV includes the within-round slot and selected profile. The learner samples the baseline and each untried option before using a discounted upper confidence bound.

Wall time in the table is `elapsed_ms`, measured around selection, scheduling, result validation and scoring. It excludes job construction, preparation of fixed-profile substitutions, report generation and disk I/O. The reward uses `wall_ms`, measured through executor return before output verification and learner update. Minor timer and OS differences are expected. The [score](../docs/learning.md) is a configurable engineering objective. A 55% increase in reward does not imply a 55% speedup.

### Local workloads

Four scenarios × three independent sequences × 16 rounds × four policies = **768 runs** on one Windows host. All 12 branch values and the final sum of 78 were verified each time. Each policy sees the same task delays for the same stream and step. Seeds are 11000 + 100 × stream + step (one-based). Policy order is shuffled with the same seed plus 900. Each sequence starts from an empty history and fresh learner. Gamma is .85 and the exploration coefficient is .075.

- Default uses 12 simulated calls of 160 tokens each and a local merge. Base latency is 13–19 ms. Each active request beyond service capacity adds 45 ms at entry.
- Paced limits the work pool to two. Default and economy have an upper bound of six. All arms have six workers, a separate one-slot merge pool and a 55 ms work latency target.
- Economy substitutes six deterministic local handlers and six simulated 40-token calls. They still share the same work budget and congestion penalty, with 29 ms and 25 ms extra latency respectively. These numbers define the synthetic trade-off. No actual provider savings can be inferred from these rows.

| Scenario | Service capacity | Wall / P95 / cost / occupancy weights |
| --- | --- | --- |
| Speed | 6 | .70 / .20 / .05 / .05 |
| Budget | 6 | .10 / .10 / .75 / .05 |
| Limited | 2 | .35 / .35 / .20 / .10 |
| Shift | 6 for eight rounds, then 2 | .35 / .35 / .20 / .10 |
| Flash | 3 concurrent branches | .20 / .10 / .65 / .05 |

Local normalization targets are 100 ms wall time, 40 ms task P95 and 1000 cost units. Cost is one unit per token plus 20 per request. All numbers are workload assumptions.

### Live model comparison

One sequence of six rounds for each of three policies, with rotating execution order, used **72 DeepSeek Flash requests and 1461 reported tokens**. No extra model calls were made for learning. Both model routes use the same `deepseek-flash` alias, arithmetic inputs and answer checks. The default gives each role a full instruction. The brief route sends the expression followed by an integer-only instruction. Both require 19, 11, 6 and 24 from the two inventory roles, holds and planner. All 18 runs passed. These are small arithmetic tasks and do not test general model quality.

| Profile | Mean wall ms | Mean task P95 ms | Tokens per run | Total tokens |
| --- | ---: | ---: | ---: | ---: |
| v0.5 default | 1057.3 | 615.8 | 116 | 696 |
| v0.5 brief | 1070.6 | 607.1 | 59 | 354 |
| v0.6 online | 1166.2 | 642.8 | 68.5 | 411 |

The learner picked default once, explored brief once, then chose brief in the last four rounds. The short prompt accounts for the token savings. The learner used 40.9% fewer tokens than default but 57 more tokens in total than fixed brief. Its mean wall time increased 10.3% versus default. Network and model variability prevent attributing this difference to scheduler overhead. Each graph has four calls, so P95 is the slowest call. Cost here is total reported tokens, not a currency amount. Targets are 1000 ms, 600 ms and 100 tokens. Gamma is .9 and exploration is .05.

## Reproduce

Use a full checkout with Python 3.11+ and the baseline commit available locally. New trials require a fresh output directory. These commands work offline.

```sh
python -m benchmarks.dashboard --online
python -m benchmarks.online --summary --out benchmarks/results/online-local
python -m benchmarks.online --summary --out benchmarks/results/online-live
python -m benchmarks.online --out out/repeat06
python -m benchmarks.dashboard --online --local out/repeat06/runs.csv --output out/repeat06.html
```

To repeat only the live experiment with a key file outside the checkout, the following command sends 72 paid requests on a complete run. Use `--live out/paid06/runs.csv` to rebuild the dashboard with the new live results.

```sh
python -m benchmarks.online --out out/paid06 --live-key-file /path/to/key.txt
```

First-stream final traces are available for [budget](../examples/learn-budget.json) and [live](../examples/learn-live.json).
