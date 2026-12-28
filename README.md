# CallBraid

**How many tools should your agent run at once?** Record one run, then replay the same work at different concurrency limits without calling a model or a tool again.

[![CI](https://github.com/CalicoCaaat/callbraid/actions/workflows/ci.yml/badge.svg)](https://github.com/CalicoCaaat/callbraid/actions/workflows/ci.yml)
[简体中文](README.zh-CN.md) · [Download offline demo](https://github.com/CalicoCaaat/callbraid/releases/latest/download/callbraid-demo.html) · [Trace format](docs/trace.md) · [MIT](LICENSE)

## New in 0.9 · Learn under cost, error and tail-latency constraints

The scheduler learns from consecutive team decisions, adapts its spending penalty, and checks alternatives against Bayesian error estimates and empirical CVaR. A collection budget accounts for randomized history before online work starts.

```sh
python -m callbraid risk --rounds 10 --target 1000 --tail-ms 110
python -m benchmarks.risk_stats
```

Both commands run offline from the checkout. Inspect **out/risk/report.html** and **out/risk-comparison.html**. Against a budget-matched v0.8, the slowest 10% of simulated graphs averaged 4.54 ms less, while the overall mean rose 1.47 ms. Reward gains were inconclusive. Both versions chose the same action on 118 of 120 live pairs. On short streams, replaying common DeepSeek outcomes erased the difference.

[Algorithm and operating limits](docs/risk.md) · [Study and raw data](benchmarks/RISK.md) · [Bilingual viewer](https://github.com/CalicoCaaat/callbraid/releases/download/v0.9.0/risk-comparison.html)

## 0.8 · Schedule a team within a token budget

Set a total allowance for a stream of graphs. CallBraid reserves enough to run the baseline for every remaining graph and adjusts a price after each run. Use randomized history to estimate fixed policies with IPS, SNIPS and doubly robust evaluation. These estimates can initialize the scheduler.

```sh
python -m callbraid budget --rounds 8 --target 1000
python -m benchmarks.budget_stats
```

Both commands work offline from the checkout. Open **out/budget/report.html** for the ledger or **out/budget-comparison.html** to compare 15 configurations with paired bootstrap intervals.

Against v0.7, the full controller used **16.7% fewer simulated tokens** and took **12.3% longer**. All 120 simulated streams met the cap. The reserve depends on reliable per-profile bounds and complete usage accounting. In the small DeepSeek check, collecting fresh logs cost more than the target batch saved.

[API and assumptions](docs/budget.md) · [Study and raw data](benchmarks/BUDGET.md) · [Download the interactive report](https://github.com/CalicoCaaat/callbraid/releases/download/v0.8.0/budget-comparison.html)

## 0.7 · Contextual scheduling with bounded exploration

Give a team a pre-run pressure estimate and an input token count. Each workload bucket learns separately. A probe budget limits tests of unfamiliar options. Compatible evidence from a named source can inform a new scope. The scheduler filters dominated profiles on four dimensions before applying discounted UCB.

```sh
python -m callbraid context --scope source --out out/source
python -m callbraid context --scope target --transfer-from source --resume out/source/state.json --out out/target
python -m benchmarks.dashboard --context
```

These examples run offline from a Python 3.11+ checkout. Inspect **out/target/report.html** for pre-dispatch estimates and **out/context-comparison.html** for the release comparison and four ablations. The guard enforces a probe count. A trial can still exceed a latency or spending target.

Across four synthetic workloads, v0.7 took 30.2% less target time and used 61.8% more simulated tokens. Charging all source collection time to this batch erased the time saving. The small live DeepSeek comparison showed a lower mean reward for v0.7. [Decision rules](docs/contextual.md) · [Results, costs and limitations](benchmarks/CONTEXT.md) · [Download the dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.7.0/context-comparison.html)

## 0.6 · Learn which scheduling profile fits your workload

Give a team a set of approved execution profiles and choose how much to value wall time, task P95, usage cost and worker occupancy. A discounted upper confidence bound selects one profile per graph, then updates from the actual outcome. The underlying scheduler still enforces resource limits and watches for drift.

```sh
python -m callbraid learn --priority budget --rounds 8 --out out/learn
python -m callbraid learn --priority budget --resume out/learn/state.json --out out/resumed
python -m benchmarks.dashboard --online
```

These commands run offline from a Python 3.11+ checkout. Open **out/online-comparison.html** and pick a round to inspect the decision. The demo uses simulated usage. For one-off work or a known optimal route, use a fixed profile to avoid exploration.

In the capacity-limited simulation, average wall time fell 27.5% versus the v0.5 default. On the healthy speed-first workload, exploration added 45.8%. Across six live DeepSeek rounds, learning used 68.5 tokens per run versus 116 by default and 59 with a fixed short prompt. [API and scoring](docs/learning.md) · [Experiment and raw data](benchmarks/ONLINE.md) · [Download the dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.6.0/online-comparison.html)

## 0.5 · Decide when to trust history

Use past runs to choose an initial service window, watch outstanding requests for slowdown and suspend predictions for the affected pool until it stabilizes. Run registered specialists on separate workers, with role restrictions and resource checks at both the coordinator and worker.

```sh
python -m callbraid cluster --out out/cluster
python -m callbraid report examples/dynamic-recovery.json -o out/recovery.html
python -m benchmarks.dashboard --dynamic
```

From a checkout, these commands run offline on Python 3.11+. The first launches two local worker processes and verifies an inventory handoff. The [multi-host guide](docs/cluster.md) covers SSH forwarding, confidence settings and failure handling. Existing `Predictive()` behavior remains the default for callers using that policy.

**Measured trade-off.** With aged history and a capacity drop, median task P95 fell 60.0% while batch time rose 4.7%. Two local TCP workers finished an uneven workload 20.2% faster than a static v0.4 adapter. Three live DeepSeek pairs showed a 17.8% increase in median time. [Open the benchmark notes](benchmarks/DYNAMIC.md) · [Download the offline dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.5.0/dynamic-comparison.html)

## 0.4 · Schedule a team from past runs

Three specialists count stock and holds. A planner receives just their totals and checks that 24 units are available. Run this example from a checkout with Python 3.11+ and no API key.

```sh
python -m callbraid team --out out/team
python -m callbraid team --history out/team/trace.json --out out/warm
python -m benchmarks.dashboard --teams
```

Open **out/warm/report.html** to inspect the handoffs and resource windows. A role can reserve an API slot and several memory units together. Each primary service adjusts its own concurrency. With compatible history, the scheduler also estimates role durations and starts the longest remaining dependency chains first. The budgets are logical units in one asyncio process.

In four synthetic workloads the history-based runner beat v0.3 on three. When service capacity dropped from six to two, stale history cost 38.1% relative to a fresh v0.4 start. Omit history when resource conditions change. [Build your own team](docs/teams.md) · [Compare all trials](https://github.com/CalicoCaaat/callbraid/releases/download/v0.4.0/team-comparison.html) · [Method and raw data](benchmarks/TEAMS.md)

## 0.3 · Adaptive concurrency

Start small, probe higher limits and back off when tools slow down or signal overload. Fixed concurrency remains the default. The new policy also works with `run()`, `dispatch()` and `agent()`. A model session carries feedback across batches.

```sh
python -m callbraid demo --adaptive --workers 8 --start 2 --target-ms 200
python -m callbraid report examples/adaptive-trace.json -o out/adaptive-report.html
python -m benchmarks.dashboard
```

Open **out/comparison.html** to explore 135 local trials and 9 live DeepSeek sessions. The adaptive policy beat fixed 4 in two of three local scenarios. A known, well-tuned fixed limit was faster in every scenario. [Download the dashboard](https://github.com/CalicoCaaat/callbraid/releases/download/v0.3.0/comparison.html) · [Policy and results](benchmarks/README.md) · [Recorded adaptive trace](https://github.com/CalicoCaaat/callbraid/releases/download/v0.3.0/adaptive-report.html)

## Profile a live model

![A recorded DeepSeek turn, three simultaneous stock lookups and the final model response](docs/model.png)

Two real DeepSeek requests took **2.95 s** of this **3.08 s** run. Three synthetic inventory reads overlapped. Even perfect tool parallelism leaves most of the wait in the model requests. [Download the offline recording](https://github.com/CalicoCaaat/callbraid/releases/download/v0.2.0/deepseek-report.html) or rebuild it from the checkout without a key.

```sh
python -m callbraid report examples/deepseek-trace.json -o out/recorded.html
```

For a **paid** check, choose one provider. Keep the corresponding key in DEEPSEEK_API_KEY or OPENAI_API_KEY, or use `--key-file` with a separate UTF-8 key file outside the checkout.

```sh
python -m callbraid live
# Alternative with an OpenAI model ID that supports function calls
python -m callbraid live --provider openai --model YOUR_MODEL_ID
```

Open `out/live/report.html`. The check validates all three calls and the final answer. The default DeepSeek client uses the rolling `deepseek-flash` alias with thinking disabled. The OpenAI transport was tested with mocked responses. See the [model loop guide](docs/model-loop.md) and [custom tools example](examples/model_loop.py) for budgets, error handling and data sent to providers.

## Try it in a minute

Python 3.11+ with no third-party runtime dependencies. The demo uses local async sleeps, so you can run it offline with no API key.

```sh
git clone https://github.com/CalicoCaaat/callbraid.git
cd callbraid
python -m callbraid demo
```

Open **out/report.html** in your browser. Drag the worker slider from 1 to 4, then up to 9. In this synthetic review, adding workers eventually stops helping because review and summarization have to wait for their inputs. Select **Find duplicates** to inspect a failed attempt, its backoff, and the successful retry.

```sh
python -m callbraid stats out/trace.json
python -m callbraid report out/trace.json -o out/rebuilt.html
```

The one-file report works offline in English and Chinese. It includes no external scripts, fonts or analytics. To use the library in another project, run `python -m pip install .` in this checkout or install the wheel from [Releases](https://github.com/CalicoCaaat/callbraid/releases).

## Handle a model's tool calls

Pass the decoded list of function calls from a Chat Completions style assistant message. The handler registry is explicit. A batch can complete out of order and still return tool messages in request order.

```python
import asyncio
from callbraid import dispatch

async def stock(sku):
    return {"available": {"mug": 12, "hat": 3}[sku]}

calls = [
    {"id": "a", "type": "function",
     "function": {"name": "stock", "arguments": '{"sku":"mug"}'}},
    {"id": "b", "type": "function",
     "function": {"name": "stock", "arguments": '{"sku":"hat"}'}},
]
batch = asyncio.run(dispatch(calls, {"stock": stock}, limits={"stock": 2}, timeout=5))
print(batch.messages)
```

Use this for **independent, authorized calls**. The adapter checks names, IDs, JSON arguments and signature binding for the entire batch before dispatch. Your handlers must check argument values, permissions and side effects. A handler can return text or a JSON-serializable value. Handler failures produce a tool message containing only the exception type. [Full example](examples/chat_tools.py).

## When one tool needs another

```python
import asyncio
from pathlib import Path
from callbraid import Tool, render, run

async def read_issue(_):
    return "Add CSV export"

async def read_ci(_):
    return "12 tests passed"

async def summarize(inputs):
    return f"{inputs['issue']} — {inputs['ci']}"

result = asyncio.run(run([
    Tool("issue", read_issue, pool="git", timeout=5, retries=1),
    Tool("ci", read_ci, pool="git"),
    Tool("brief", summarize, needs=("issue", "ci")),
], workers=4, limits={"git": 2}))

if result.ok:
    print(result.values["brief"])
Path("review.html").write_text(render(result.trace), encoding="utf-8")
```

- **Bound concurrency** globally and per pool. A busy pool does not block unrelated ready calls.
- **Handle failure** with optional per-attempt timeouts and fixed backoff in seconds. Retries default to zero. By default only TimeoutError and ConnectionError are retryable. Slots are released during backoff. Only retry idempotent work.
- **Isolate branches** by skipping descendants of failed calls. Cancelling the runner cancels and drains in-flight tasks. Async tools must cooperate with cancellation.
- **Share timing carefully.** Traces omit arguments, outputs and exception messages. Labels, pool names, exception types and dependencies are visible. Check them before sharing.
- **Interpret estimates** as fixed-duration simulations. Replay holds outcomes and pool limits constant. The dependency floor ignores resource contention. See [the worked example](docs/trace.md).

CallBraid supports small graphs and bounded model loops. The model chooses tools. Handlers are responsible for access control, side effects and rate limits.

## Development

```sh
python -m unittest discover -s tests -v
python -m examples.chat_tools
python -m examples.review_graph
```

See [Contributing](CONTRIBUTING.md) for the optional browser test and style checks.
