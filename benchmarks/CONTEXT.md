# v0.7 vs v0.6 and four leave-one-out ablations

[Local CSV](results/context-local/runs.csv) · [Live CSV](results/context-live/runs.csv) · [Runner](contextual.py) · [Algorithm](../docs/contextual.md) · [Interactive dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.7.0/context-comparison.html)

## Main result

Across 192 local target runs per policy, contextual selection reduced mean elapsed time by 30.2% and mean per-graph P95 by 21.8%. Simulated token use increased 61.8%. The weighted score rose 3.0%. The guard favored faster, more expensive routes. Charging all source collection time to this one target batch erased the time saving. The small live comparison also showed a lower reward. Use recorded history when it is relevant and already available.

Each cell below is **v0.6 → v0.7**. Latency units are milliseconds. Each local row covers 48 targets per version, including cold starts, exploration and rollback.

| Scenario | Mean elapsed | Mean task P95 | Tokens per run | Cost units | Reward |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pressure switches | 206.9 → 154.0 | 94.8 → 67.2 | 1255 → 1605 | 1447.5 → 1822.5 | .4362 → .4511 |
| Input size | 123.4 → 62.3 | 42.2 → 31.1 | 4815 → 8866 | 4987.5 → 9081.0 | .5145 → .5305 |
| Reversed source | 221.2 → 158.2 | 92.8 → 74.8 | 1115 → 1710 | 1297.5 → 1935.0 | .4333 → .4512 |
| Steady | 84.6 → 69.2 | 36.6 → 35.1 | 1185 → 1360 | 1372.5 → 1560.0 | .5524 → .5612 |
| Local mean | 159.0 → 110.9 | 66.6 → 52.1 | 2092.5 → 3385.3 | 2276.3 → 3599.6 | .4841 → .4985 |
| DeepSeek Flash | 1165.0 → 1129.7 | 654.6 → 662.7 | 68.5 → 78 | 68.5 → 78 | .5624 → .5456 |

Local occupied worker fraction increased from 67.8% to 74.9%. It includes I/O waits. It does not measure device utilization. A higher reward reflects the configured preferences. It can coexist with a higher bill.

## Ablations

These are paired target comparisons with the same local task seeds, feature stream, profile menu and objective. Each row covers 192 executions. Positive differences favor the complete learner. The v0.6 row is the published baseline, not an ablation.

| Policy | Elapsed ms | P95 ms | Cost | Occupancy | Reward | Full minus row | Probes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| v0.6 discounted UCB | 159.00 | 66.59 | 2276.25 | 67.84% | .48410 | +.01438 | 72 |
| v0.7 full | 110.94 | 52.05 | 3599.63 | 74.85% | .49848 | — | 28 |
| No context | 138.04 | 65.36 | 2810.25 | 74.87% | .49296 | +.00552 | 38 |
| No guard | 121.73 | 51.52 | 2032.88 | 72.61% | .50692 | −.00844 | 39 |
| No transfer | 122.15 | 52.69 | 3344.25 | 70.99% | .48950 | +.00898 | 46 |
| No Pareto filter | 110.94 | 52.45 | 3571.50 | 75.79% | .49836 | +.00012 | 29 |

- **Context** separated short/long inputs and quiet/busy pressure. Removing it pooled both local and source evidence. The largest visible latency differences were in the two pressure-switch scenarios. For the size workload, the full scheduler chose the same counts of default and economy in both input buckets. There is no clear evidence that length alone improved routing.
- **Guard** lowered probes from 39 to 28 versus the unguarded v0.7 selector. There were 17 budget interventions and 12 forced baseline decisions. The unguarded arm achieved the highest average reward and lower cost. It also had 15 rounds with task P95 above 100 ms versus 21 for full. The guard limits attempts, not realized tail risk. Removing it disables the probe share, observed performance limits and rollback together. Hard resource caps and v0.5 drift control stay active.
- **Transfer** gave the largest positive mean reward difference among the four removals. When source and target pressure relationships were reversed, full scored .4512 vs .4496 without transfer, but P95 worsened from 66.6 to 74.8 ms. Source mismatch can still hurt.
- **Pareto** filtering changed the selected profile in 26 matched rounds relative to the no-filter arm. The mean reward difference was only .00012. Timing noise and sequential feedback can also change later choices. There is no reliable advantage demonstrated here.

### Mean reward by workload

| Scenario | Full | No context | No guard | No transfer | No Pareto |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pressure switches | .4511 | .4372 | .4715 | .4469 | .4576 |
| Input size | .5305 | .5409 | .5451 | .5080 | .5255 |
| Reversed source | .4512 | .4363 | .4509 | .4496 | .4469 |
| Steady | .5612 | .5574 | .5602 | .5534 | .5636 |

The full-minus-v0.6 reward differences averaged across all four scenarios for each of the three seed streams were +.01306, +.00656 and +.02352. Within individual scenarios some streams reversed direction. Rounds share state. Three streams and one live sequence are insufficient for a general speedup or significance claim. Removing one component changes subsequent feedback, so the differences cannot be added as independent effects.

## Accounting for source evidence

Local source collection ran each profile once per available bucket with separate seeds. Each compatible ablation reused a copy of the same snapshot. Source measurements do not enter target means. If collecting the source only for the full policy, the total for 192 target runs changes as follows.

| Local work | Runs | Total measured seconds | Simulated tokens |
| --- | ---: | ---: | ---: |
| v0.6 targets | 192 | 30.528 | 401760 |
| v0.7 targets | 192 | 21.301 | 649968 |
| Separate source runs | 63 | 9.559 | 196272 |
| v0.7 with source collection | 255 | 30.860 | 846240 |

The one-batch total was 1.1% slower with source collection included. This sums measured scheduler calls, not the time spent running the whole benchmark harness.

## Live comparison

Two source runs and six paired target rounds sent **56 DeepSeek Flash requests** with the `deepseek-flash` alias, consuming 1054 reported tokens. Every run used the same four-role arithmetic graph and verified 19, 11, 6 and 24. The source reuses this synthetic inventory task under another scope. It does not demonstrate generalization to unseen business tasks. The guard delayed the first trial of the short prompt until round three. v0.6 switched in round two. The live trajectory used a constant short/quiet bucket and did not test pressure detection. Four-way ablations were local only.

| Phase | Runs | Requests | Tokens | Elapsed ms total |
| --- | ---: | ---: | ---: | ---: |
| Source | 2 | 8 | 175 | 2120.04 |
| v0.6 target | 6 | 24 | 411 | 6989.71 |
| v0.7 target | 6 | 24 | 468 | 6778.06 |

Target elapsed time fell 3.0%, mean task P95 rose 1.2%, tokens rose 13.9% and reward fell 3.0%. With source collection charged to v0.7, totals were 8898.10 ms and 643 tokens. Network variance and the small sample prevent attributing the elapsed-time difference to the algorithm. With four attempts, P95 is simply the slowest call.

## Protocol and workload assumptions

The runner imports [v0.6.0 at f4f5f45](https://github.com/CalicoCaaat/callbraid/commit/f4f5f455e247a3e788780f302b8ae6a36270120c) via Git archive. The local matrix comprises 4 scenarios × 3 streams × 16 rounds × 6 policies = 1152 target graphs, plus 63 source graphs. All outputs passed validation. Policies alternate order in live pairs. Local order is shuffled with seed 33000 + 100 × stream + step + 1000. Each target round uses the same workload seed for every policy, 33000 + 100 × stream + step. Source seeds use 22000 instead of 33000. No target result is used to train a source. Every policy retains its own last three target graphs for guarded prediction, independent of the contextual bandit.

Local trials run the [v0.6 synthetic graph](ONLINE.md) with 12 branches, one join and a six-worker budget. Default simulates 12 calls, paced caps work concurrency at two, and economy replaces six calls with local work and shortens the other six. Output values must equal 1 through 12 with a final sum of 78. Timings use real asynchronous sleeps on one Windows computer. Model usage and pressure are simulated. A pre-run feature is supplied by the generator. The pressure signal perfectly describes target capacity in the switching scenarios. This is a favorable assumption that can fail in deployment.

- Mixed shuffles eight low-pressure and eight high-pressure observations per stream. Pressure .2 maps to capacity six and .8 to two. Reversed source swaps that relationship only in training.
- Size uses the same balanced shuffle with constant low pressure. Long input adds 1536 prompt tokens to each default-format branch. Compact and local routes keep their original metering. Steady always uses a short input and capacity six.
- Signal shuffle seed is 7300 + stream. Local targets use reward weights .35 wall, .30 P95, .30 cost and .05 occupancy. Targets are 100 ms, 40 ms and 1000 cost units. Cost is tokens plus 20 per request. Live weights are .20, .10, .65 and .05 with targets 1000 ms, 600 ms and 100 tokens. Live cost is reported tokens, not currency.
- All learners use discount .85 and exploration .075. Full uses a 40% prefix budget per bucket, maximum slowdown 2.5 times the local baseline and four-round cooldown. Source collection disables the probe guard and Pareto filter to observe each option once in each source bucket. Unmeasured alternatives may still incur a slow or expensive probe.
- The dashboard marks a frontier across policies' measured means. A trace shows the separate pre-decision frontier across eligible profile estimates. Reported wall time includes selection, graph execution, verification and update. Trace analysis, file I/O and generator setup are excluded. The internal reward clock stops before validation and update. Task P95 is the mean of per-graph nearest-rank attempt percentiles.

## Reproduce

Use Python 3.11+ from a full checkout containing the baseline commit. The first three commands inspect the recorded data. The last two run new offline comparisons and combine them with recorded live results.

```sh
python -m benchmarks.dashboard --context
python -m benchmarks.contextual --summary --out benchmarks/results/context-local
python -m benchmarks.contextual --summary --out benchmarks/results/context-live
python -m benchmarks.contextual --out out/repeat07
python -m benchmarks.dashboard --context --local out/repeat07/runs.csv --output out/repeat07.html
```

Only the following optional command uses the API. It sends 56 paid requests on a successful run. Keep the key outside the checkout and use a fresh output directory. Pass the new CSV to the dashboard via `--live out/paid07/runs.csv`.

```sh
python -m benchmarks.contextual --out out/paid07 --live-key-file /path/to/key.txt
```

Inspect the [mixed](../examples/context-mixed.json) and [live](../examples/context-live.json) final full-policy traces from stream one with `python -m callbraid report`.
