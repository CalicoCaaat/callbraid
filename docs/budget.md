# Finite-horizon scheduling and offline evaluation

[Release study](../benchmarks/BUDGET.md) · [Contextual selection](contextual.md) · [Example with real agents](../benchmarks/budget_live.py)

## Try the controller offline

```sh
python -m callbraid budget --rounds 8 --target 1000
```

Open `out/budget/report.html` and inspect `rounds.json`. This runs a real async graph with simulated tokens. The compact baseline uses 240 tokens and the alternative uses 1920. Start with the cheapest acceptable implementation as profile zero. This example uses no historical data.

## Evaluate a frozen policy

```python
from callbraid import LoggedAction, evaluate

# Toy data with known behavior probabilities. Use actual logged probabilities in practice.
probs = {"compact": 0.5, "parallel": 0.5}
log = [
    LoggedAction("short-quiet", a, probs, r, cost)
    for a, r, cost in [
        ("compact", .60, 34), ("parallel", .70, 134),
        ("parallel", .69, 137), ("compact", .61, 35),
        ("compact", .60, 35), ("compact", .62, 32),
        ("parallel", .72, 135), ("parallel", .70, 137),
    ]
]
value = evaluate(log, {"short-quiet": "parallel"})
print(value.reward.dr, value.cost.dr, value.ess, value.max_weight)
```

Each row records the pre-action bucket, chosen profile, full probability distribution at selection time, realized reward in [−1, 1] and nonnegative cost. Keep invalid outcomes (reward −1). Use only comparable objectives, workloads and prices. Do not infer propensities from action frequencies. Old deterministic v0.7 traces cannot supply randomized support for unseen alternatives.

For a fixed deterministic policy π, set w = 1[action = π(bucket)] / p(π(bucket)). For either outcome y the returned estimators are

- **IPS** = mean(w y)
- **SNIPS** = sum(w y) / sum(w)
- **DR** = mean(m + w (y − m)). Alternate rows within each bucket into two folds. Predict m from the other fold's mean for this bucket and target action, falling back to zero when that cell is empty.
- **ESS** = sum(w)² / sum(w²). Inspect the maximum weight as well. No clipping in the evaluation API.

The evaluator rejects missing target probabilities, zero support, and buckets without a single match. Supply independent randomized examples with correctly logged probabilities and no unobserved action-dependent selection. The two folds assume independent observations. Do not treat correlated sequential logs as independent. No counterfactual trajectory or adaptive-policy value is estimated. Policy selection and final performance reporting require separate data.

Method references include [Dudík, Langford & Li on doubly robust evaluation](https://arxiv.org/abs/1103.4601) and [Swaminathan & Joachims on self-normalization](https://papers.neurips.cc/paper_files/paper/2015/hash/39027dfad5138c9ca0c474d71db915c3-Abstract.html).

## Schedule a stream

```python
from callbraid import BudgetedScheduler, Profile, Objective, Context

scheduler = BudgetedScheduler(
    [Profile("compact"), Profile("parallel", routes={"brief": "detail"})],
    target=94, horizon=12, bounds={"compact": 88, "parallel": 216},
    metered=("brief", "detail"), log=log,
    objective=Objective(.65, .20, .10, .05, wall_ms=1800, p95_ms=1000, cost_target=94),
)

async def dispatch(tasks, roles, verify):
    return await scheduler.run(
        tasks, roles, scope="records", workers=2,
        capacities={"brief": 1, "detail": 2, "merge": 1},
        context=Context(pressure=0), verify=verify,
    )
```

One sequential scheduler shares **one wallet across all scopes and contexts**. Use separate instances for different workloads. The optional offline prior is shared by bucket and action across this wallet. Supply a complete logging menu with positive probabilities. Each bucket/action with ESS ≥ 4 gets two pseudo-observations by default. Clamp DR estimates only when constructing priors, to the reward range and the declared cost range. Discount prior mass by γ once per completed round in that bucket and workload. In the absence of evidence use the cost bound. Offline evidence does not count as a successful online probe, bypass the baseline, or supply Pareto dimensions.

Let B = horizon × target and U(a) be a declared worst-case cost. Before each dispatch with h rounds left, require

```text
spent + U(a) + (h − 1) U(baseline) ≤ B
index = blended_reward − price × blended_cost / target + UCB_bonus
price_next = max(0, price + step_size × (actual_cost / target − 1))
```

The baseline must fit the target. Inductively, if realized cost ≤ U(a), the remaining baseline runs still fit. Filter for affordability before Pareto comparison. The existing exploration limit, cooldown, transfer checks and rollback still apply. The index uses the discounted online estimate blended with the prior. Unobserved arms without a prior retain an infinite exploration index subject to the gates. Exploitation uses the same price without the bonus. The price regulates spending speed. Only the reserve enforces feasibility. Set `step_size=0` for a simpler controller or omit `log` for cold start. `reserve=False` removes the total cap for experiments.

### Operating limits

- Price units are `tokens × per_token + requests × per_request`. Use integer units when possible. `objective.cost_target` normalizes the reward, independently of the ledger target.
- Declare **all** paid roles in `metered` and provide conservative bounds across inputs, retries and tool loops. Use provider-side limits as well. Unknown usage, including ambiguous retries, or an observed overrun raises `BudgetError` and locks the ledger. Async cancellation or exceptions after selection also leave it locked. Verify actual spend externally before allocating any new budget. No controller can undo an already billed request.
- A failed quality check still spends measured cost. `Run.ok` tracks execution. Read `trace["team"]["learning"]["status"]` for validation.
- Save `scheduler.snapshot()` after a settled run. Restore only trusted, latest checkpoints on a fresh instance with identical settings and priors. A signature detects configuration differences. Snapshots cannot protect against tampering, stale copies, process crashes or multiple writers. Reconcile across processes separately.
- In the trace, `decision.gate == "budget"` still means the exploration quota. `learning.budget.excluded` lists profiles removed for cost. The trace contains no raw offline observations.
