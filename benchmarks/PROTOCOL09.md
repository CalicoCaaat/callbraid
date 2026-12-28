# 0.9 evaluation plan · 2026-12-28

Local design recorded before evaluation. No external preregistration. No tuning
on measured results. Retain unfavorable comparisons. Primary question: with
the same historical information and total allowance, how do constrained TD
learning and risk gates change verified reward and upper-tail wall time?

## Paired synthetic study

40 independent seed blocks (0–39), four scenarios per block (stationary,
burst, hidden shift, unreliable fast path), 64 graphs per stream. Common
random numbers for demand, action-specific failures and shocks. Decisions
can affect the next step through congestion and remaining funds. Use the
v0.8 three-wave latency/cost generator, additional stalls and invalid outputs,
and the same 0.65/0.20/0.10/0.05 objective. Invalid results score −1 and
consume tokens. Report each scenario, pooled averages, failures, worst
stream, online and all-in tokens, cap breaches and wall time. The empirical
CVaR at .90 is the average of the worst 10% of graph wall times in each
stream with fractional boundary weight.

Primary control: load v0.8.0 commit 1d402a2e95ce6a9b513a9ac17abcc13af59d2998,
same randomized prefix, residual wallet, arms, objective and feedback.
Per-graph all-in allowance 1200, acquisition cap 20% of the stream. Up to
40 uniform randomized observations in a separate pre-shift environment.
Stop before the next worst-case request would exceed the acquisition cap.
No use of withheld observations in the full policy. Both versions use ESS
threshold 2, step .12, discount .92, exploration .08, and default guardrails.
Round the net online allowance down to whole tokens per graph.

Full v0.9 uses one-step Q-learning (TD rate .35, discount .7, mixing .35),
AdaGrad dual price, Beta(1,9) posterior with alarm at P(error > .15) > .45,
and a 200 ms CVaR gate. Window 16 bucket decisions. Run leave-one-out
ablations disabling TD, adaptive step, Bayesian gate, CVaR gate and acquisition
accounting separately. The last buys the full log and ignores the charge
during deployment. Report the true all-in cost. Also compare no history,
sunk full history, fixed low cost, fixed mixed, v0.8 without price and
v0.8 without history. Keep the same hard online reserve on adaptive arms.

Two co-primary endpoints: full minus matched v0.8 mean reward and CVaR.
Average within stream, then equally across scenarios. Resample entire seed
blocks in pairs 5000 times (seed 8080). Report percentile 95% intervals
and Bonferroni 97.5% intervals for the two primary contrasts. All other
contrasts exploratory. No stopping based on significance.

## Paid external check

One shared randomized history of up to 24 graphs (uniform, seed 951),
12% of 120 × 132 tokens for acquisition, then 12 fresh paired streams of
10 graphs. Allocate actual historical charges equally across streams.
Two DeepSeek Flash specialists and a local verifier per graph. Six task
families spanning arithmetic, field extraction, classification, sorting,
inventory and routing. Exact normalized outputs. Compact serial vs detailed
parallel. Same prompts per action in both policies, 12 output tokens per
request, no thinking, no retries. Worst-case bounds 106 and 240. Wall
CVaR guard 1800 ms. Retain 0.8 live objective normalizers.

Each pair uses the same input, order balanced 5/5 in every stream and shuffled
before execution. No live ablation fishing. Log counts, status, choices, order
and timing without raw responses or credentials. Stop on ambiguous usage,
publish partial coverage if interrupted. Compare paired stream means with
exploratory bootstrap intervals conditional on the shared history. One
provider/time period, correlated latency and only ten graphs per stream
limit inference. Report the cost of history both separately and amortized.
