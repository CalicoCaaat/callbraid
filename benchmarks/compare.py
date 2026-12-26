"""Paired, real-clock scheduler comparisons. Network is strictly opt in."""

import argparse
import asyncio
import csv
import json
import math
import random
import statistics
from pathlib import Path

from callbraid import Adaptive, ChatClient, ChatError, Tool, analyze, run
from callbraid.live import inventory

SCENARIOS = ("open", "limited", "shift")
FIXED = tuple(range(1, 9))
SEED = 9103


async def workload(scenario, repeat, cap, policy):
    """Service time depends on occupancy at admission, not on the scheduler name."""
    rng = random.Random(SEED + repeat)
    delays = [rng.randint(18, 26) for _ in range(48)]
    active = 0
    peak = 0
    overloaded = 0

    def lookup(i):
        async def call(_):
            nonlocal active, peak, overloaded
            capacity = {"open": 8, "limited": 3, "shift": 2 if 12 <= i < 36 else 8}[scenario]
            active += 1
            peak = max(peak, active)
            excess = max(0, active - capacity)
            overloaded += int(excess > 0)
            try:
                await asyncio.sleep((delays[i] + 55 * excess) / 1000)
                return i
            finally:
                active -= 1

        return call

    result = await run(
        [Tool(f"lookup {i + 1}", lookup(i)) for i in range(len(delays))],
        workers=cap,
        adaptive=policy,
        title=f"Local benchmark / {scenario}",
    )
    if not result.ok or sorted(result.values.values()) != list(range(48)):
        raise RuntimeError("incomplete workload")
    return result.trace, peak, overloaded


def measure(trace):
    stats = analyze(trace)
    model = stats["model"]
    turns = set(model["turns"]) if model else set()
    spans = [a for row in trace["tools"] if row["name"] not in turns for a in row["attempts"]]
    times = sorted(a["end"] - a["start"] for a in spans)
    peak = max(sum(a["start"] <= b["start"] < a["end"] for a in spans) for b in spans)
    limits = [e["limit"] for e in trace.get("adaptive", {}).get("events", [])]
    return dict(
        elapsed_ms=round(stats["measured"]["ms"], 3),
        p95_ms=round(times[math.ceil(0.95 * len(times)) - 1], 3),
        tool_span_ms=round(max(a["end"] for a in spans) - min(a["start"] for a in spans), 3),
        peak=peak,
        changes=len(limits) - 1 if limits else 0,
        model_ms=round(model["ms"], 3) if model else None,
        requests=model["requests"] if model else None,
        tokens=model["prompt_tokens"] + model["completion_tokens"] if model else None,
    )


async def compare(out, repeats=5, client=None):
    live = client is not None
    scenarios = ("deepseek",) if live else SCENARIOS
    rows = []
    out.mkdir(exist_ok=True, parents=True)
    for repeat in range(repeats):
        for scenario in scenarios:
            order = [1, 3, 0] if live else [*FIXED, 0]
            if live:
                k = repeat % len(order)
                order = order[k:] + order[:k]
            else:
                random.Random(f"{SEED}-{repeat}-{scenario}").shuffle(order)
            for slot, fixed in enumerate(order):
                cap = fixed or (3 if live else 8)
                policy = (
                    None
                    if fixed
                    else (Adaptive(start=1) if live else Adaptive(start=2, target_ms=50))
                )
                label = str(fixed) if fixed else "adaptive"
                if live:
                    result = await inventory(client, workers=cap, adaptive=policy)
                    trace = result.trace
                    pressure = None
                else:
                    trace, _, pressure = await workload(scenario, repeat, cap, policy)
                row = dict(
                    scenario=scenario,
                    repeat=repeat + 1,
                    slot=slot + 1,
                    policy=label,
                    over_capacity=pressure,
                    **measure(trace),
                )
                rows.append(row)
                # Flush each observation so interrupted paid runs leave an audit trail.
                with (out / "runs.csv").open(
                    "a" if len(rows) > 1 else "w", encoding="utf-8", newline=""
                ) as f:
                    writer = csv.DictWriter(f, fieldnames=row, lineterminator="\n")
                    if len(rows) == 1:
                        writer.writeheader()
                    writer.writerow(row)
                if policy:
                    (out / f"{scenario}-{repeat + 1}.json").write_text(
                        json.dumps(trace, indent=2), encoding="utf-8"
                    )
            print(f"{scenario}: {repeat + 1}/{repeats}", flush=True)
    return rows


def summarize(rows):
    for name in dict.fromkeys(r["scenario"] for r in rows):
        subset = [r for r in rows if r["scenario"] == name]
        for policy in [*map(str, FIXED), "adaptive"]:
            group = [r for r in subset if r["policy"] == policy]
            if group:
                fields = [
                    "elapsed_ms",
                    "p95_ms",
                    "tool_span_ms",
                    "over_capacity",
                    "model_ms",
                    "tokens",
                ]
                metrics = {
                    f: round(statistics.median(float(r[f]) for r in group), 2)
                    for f in fields
                    if group[0][f] not in (None, "")
                }
                print(name, policy, metrics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int)
    parser.add_argument(
        "--live-key-file", type=Path, help="PAID DeepSeek checks instead of local trials"
    )
    parser.add_argument("--summary", action="store_true", help="only read an existing runs.csv")
    args = parser.parse_args()
    if args.summary:
        with (args.out / "runs.csv").open(encoding="utf-8", newline="") as f:
            summarize(list(csv.DictReader(f)))
        return
    if (args.out / "runs.csv").exists():
        parser.error("choose a fresh output directory")
    if args.repeats is not None and args.repeats < 1:
        parser.error("repeats must be positive")
    client = ChatClient.deepseek(key_file=args.live_key_file) if args.live_key_file else None
    try:
        rows = asyncio.run(compare(args.out, args.repeats or (3 if client else 5), client))
    except ChatError as exc:
        parser.error(str(exc))
    summarize(rows)


if __name__ == "__main__":
    main()
