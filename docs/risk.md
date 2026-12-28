# Constrained team scheduling

[Study](../benchmarks/RISK.md) · [Budget ledger and OPE](budget.md) · [Reference implementation](../callbraid/risk.py)

Run `python -m callbraid risk --rounds 10 --target 1000 --tail-ms 110` offline. Open `out/risk/report.html` for the final decision or inspect `rounds.json` for the whole stream. This demo uses simulated tokens and no paid history.

## One budget for historical observations and execution

```python
from callbraid import Acquisition, LoggedAction, Profile, RiskPolicy, RiskScheduler

bounds = {"compact": 106, "parallel": 240}
history = Acquisition(bounds, total=132 * 30, share=.12)
# A worked example with two archived observations and assigned collection costs.
for name, reward, cost in [("compact", .6, 43), ("parallel", .7, 142)]:
    if not history.reserve():
        break
    history.settle(LoggedAction("short-quiet", name,
                   {"compact": .5, "parallel": .5}, reward, cost))

scheduler = RiskScheduler(
    [Profile("compact"), Profile("parallel", routes={"brief": "detail"})],
    bounds=bounds, target=132, horizon=30, metered=("brief", "detail"),
    log=history.log, history_cost=history.spent, risk=RiskPolicy(tail_ms=1800),
)
```

Use `await scheduler.run(...)` with the [same graph interface](budget.md#schedule-a-stream). For a real collection, check `reserve()` before randomizing an action or paying for it. This checks the largest bound across the entire menu, preventing a draw-dependent stopping rule. Call `settle` once with the true propensities, reward and metered cost. If usage is missing stop collection and reconcile it. Set a finite sample count in addition to the cost cap, particularly for zero-cost observations.

Pass the assigned share of historical spend explicitly. Existing logs have zero incremental cost by default. Reuse across streams requires an allocation rule and no double charging. Use comparable objectives and prices. The two illustrative observations above fall below the default ESS threshold of four. Only supported profiles get a DR prior. Historical outcomes inform utility and expected cost. Risk gates use fresh online measurements.

With gross allowance G = horizon × target and assigned cost C, the online target is floor((G − C) / horizon). Use integer cost units. Profile zero must fit the residual target. The inherited hard reserve protects future baseline calls if the bounds hold and all billed roles are declared. It cannot enforce a provider bill, reverse an overrun, or account for hidden calls. Keep `reserve=True`. Unknown metering or cancellation locks the ledger.

## Learning rule

The controller acts once per team graph. It chooses a profile for the whole team. No language model weights are updated.

1. Use the existing workload/context key plus a low, even or high budget band. Compare remaining allowance per remaining graph with the initial online target. The cut points are 0.95 and 1.05.
2. Filter unaffordable profiles and assess online risk per workload bucket. The temporal-difference backup uses the best Q among budget- and risk-eligible actions before the Pareto and probe filters, or only the baseline on cold start or rollback. Missing Q values start at zero.
3. Define the normalized residual g = cost / online_target − 1. Store the chosen action, state and centered constrained reward z = reward − 0.5 − λg. On seeing the next state, update Q ← Q + 0.35 × (z + 0.7 max Q_next − Q). The final transition uses zero continuation. No next-state observations are read ahead.
4. For visited actions, mix 65% of the v0.8 price-adjusted estimate with 35% of Q + 0.5 − λ. The offset moves the immediate component back to the same scale. Apply the existing Pareto, UCB, probe and rollback rules. This is a hybrid tabular control heuristic with state aggregation and a changing reward. It carries no optimality or convergence guarantee.
5. Accumulate S ← S + g². Update λ ← max(0, λ + step_size × g / sqrt(1 + S)). The initial price is zero. This scalar AdaGrad rule reduces sensitivity after large cost errors. It can also adapt slowly after sustained drift.

## Risk treatment

Use the last 16 decisions in this context, then group by action. Evidence ages out even for blocked alternatives. The Bayesian gate models error indicators with a Beta(1,9) prior. With e invalid or failed graphs out of n, compute P(p > .15) under Beta(1+e, 9+n−e). Evaluate the exact integer-parameter binomial sum. Block an alternative above .45. This probability concerns a latent error rate and depends on the prior and exchangeability approximation.

For latency, average the largest (1−α)n wall times with fractional boundary mass. With α=.90 and fewer than ten samples this equals the maximum. A profile above `tail_ms` triggers an alert. No history means no CVaR estimate. The two gates restrict choices using prior observations. They cannot guarantee future latency or correctness. Profile zero remains available even under an alert. Choose a safe fallback and check `alerts` independently.

Use `RiskPolicy(blend=0)`, `adaptive=False`, `bayesian=False` or `tail=False` to disable individual mechanisms. Save `snapshot()` only after settlement. Version 4 stores the rolling observations, Q values, pending transition, accumulated squared gradients and version 3 budget ledger. Restore trusted state into a new scheduler with identical settings and history. One scheduler owns one sequential wallet.

## Background

The design uses scalar adaptive scaling inspired by [Duchi et al.](https://jmlr.org/papers/v12/duchi11a.html). See [Stooke et al.](https://proceedings.mlr.press/v119/stooke20a.html) for a different multiplier controller and [Chow et al.](https://arxiv.org/abs/1506.02188) for risk-sensitive decision making with CVaR. CallBraid uses a rolling empirical gate and makes no trajectory-level CVaR guarantee.
