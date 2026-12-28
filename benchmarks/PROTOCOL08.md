# CallBraid 0.8 evaluation plan · 2026-12-28

Local protocol fixed before the benchmark runs. No external preregistration.
Version control records subsequent changes. Report every arm including regressions.

## Questions and units

Can the controller keep total token usage at or below a fixed budget for a
complete stream? What are the changes in mean wall time, quality and objective?
Co-primary contrasts are mean tokens/graph and mean wall ms/graph, full minus
v0.7.0 (6f7b4c76ed03e3ebfce10289d2ea44d760e2060e), equally weighted across
environments. Also report stream cap breaches, mean graph-level task P95,
mean verified fraction and mean reward. Do not exclude failed graphs.
Use percentile 95% intervals from 5000 paired bootstrap draws of whole
seed blocks (seed 8080), keeping scenarios and policies together. Provide
marginal and paired intervals. For the two primary comparisons also use
97.5% intervals (Bonferroni family coverage approximately 95%). Other
contrasts and individual environments are exploratory. No per-round iid inference.

## Controlled test

Use synthetic potential outcomes for a twelve-task parallel team and join,
four execution slots, fixed per-task metering by profile with demand noise.
Cheap unchanged baseline, mixed and fast routes. Equal task answers by
construction. Quiet/busy pressure observed before dispatch. Stationary,
burst and hidden midstream slowdown environments. For each seed 0..39,
48 decisions per environment, common potential outcomes for all arms.
Budget 1000 tokens/graph on average. Also sweep 750 and 1250 on full
controller. Same objective weights (wall .65, task tail .20, cost .10,
utilization .05), normalization 120 ms, 40 ms and 1000 tokens.
Discount .92, exploration .08, default v7 guardrails. v8 price step .12,
prior mass 2 per arm before decay, minimum ESS 4, exact horizon reserve.

Compare v7, full v8, fixed cheap/mixed/fast, uniform random, epsilon-greedy
(.1 after initialization), pooled discounted UCB (v6 rule), and a cost-aware
greedy baseline (highest historical mean among affordable actions with a
reserve for remaining baseline runs, unseen actions first). Ablate price,
offline prior, and hard reserve separately. Publish paired differences for
each. Run real selector/update code in simulation, no real clock claims.

Per seed/environment collect an independent 120-graph historical uniform
log (60 per pressure bucket) before the target stream, pre-shift. Store
only sampled outcomes and true logging probabilities for estimation.
Use two-fold cross-fitted bucket/action means in doubly robust (DR)
reward and cost estimates. Freeze these before deployment. Separately
score a fixed policy (fast when quiet, mixed when busy) against its exact
potential outcomes on the same historical contexts. Report IPS, SNIPS and
DR error, overlap and logging cost. No adaptive-policy value claim.
Account for the cost of collecting new data separately from reuse.

## Live check

Opt-in DeepSeek Flash, thinking disabled, one request per specialist, two
specialists and local join. Compare a compact serial and detailed parallel
implementation. Use 16 independent historical inputs with uniform random
routing for offline initialization. Then 12 fresh matched inputs, v7 and v8
each once per input, six pairs in each order shuffled with seed 808.
Check arithmetic, extraction and classification against exact answers.
Report all usage including historical requests, correctness, latency and
profile frequencies. One evolving stream per policy, descriptive only.
No provider billing, general model quality or causal latency conclusions.
Stop on missing usage, retain partial results. No automatic paid retries.
