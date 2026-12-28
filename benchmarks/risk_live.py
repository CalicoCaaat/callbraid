"""Paid paired evaluation. Up to 528 requests. No automatic retry."""

import argparse
import asyncio
import csv
import json
import random
from pathlib import Path

import callbraid as cb

from .budget_live import NAMES, PROBS, model, run
from .teams import baseline

BASE = "1d402a2e95ce6a9b513a9ac17abcc13af59d2998"
BOUNDS = {"compact": 106, "parallel": 240}
STREAMS = 12
H = 10
TARGET = 132
FAMILIES = ("sum", "extract", "classify", "sort", "stock", "route")


def tasks(i):
    rng = random.Random(79000 + i)
    x, y, z = rng.sample(range(10, 99), 3)
    region = ("US", "UK", "JP")[i // 3 % 3]
    samples = [
        (f"{x}+{y}+{z}=? Integer only.", str(x + y + z)),
        (f"Order ID only: qty={x}, order=A{y}, bin={z}.", f"a{y}"),
        (f"{x} greater than {y}? Only yes or no.", "yes" if x > y else "no"),
        (f"Sort {x},{y},{z} ascending. CSV only.", ",".join(map(str, sorted([x, y, z])))),
        (
            f"Stock {x + 100}, sold {y}, added {z}. Remaining? Integer only.",
            str(x + 100 - y + z),
        ),
        (
            f"US=A,UK=B,JP=C. Parcel {x} to {region}. Letter only.",
            dict(US="a", UK="b", JP="c")[region],
        ),
    ]
    return {name: samples[(i + j) % 6] for j, name in enumerate(("left", "right"))}


def learner(lib, log, charge, *, horizon=H, config=None):
    profiles = [lib.Profile("compact"), lib.Profile("parallel", routes={"brief": "detail"})]
    opts = dict(
        objective=lib.Objective(
            0.65, 0.20, 0.10, 0.05, wall_ms=1800, p95_ms=1000, cost_target=94
        ),
        metered=("brief", "detail"),
        horizon=horizon,
        bounds=BOUNDS,
        min_ess=2,
        log=[lib.LoggedAction(r.bucket, r.action, PROBS, r.reward, r.cost) for r in log],
    )
    if lib is cb:
        return cb.RiskScheduler(
            profiles,
            target=TARGET,
            history_cost=charge,
            risk=config or cb.RiskPolicy(tail_ms=1800),
            **opts,
        )
    return lib.BudgetedScheduler(
        profiles, target=int((horizon * TARGET - charge) // horizon), **opts
    )


async def collect(out, key, interrupted=None):
    old = baseline(BASE, "cb_v08")
    client = cb.ChatClient.deepseek(key_file=key, max_tokens=12)
    out.mkdir(parents=True, exist_ok=True)
    # Recorded run stopped on history input 4. Account conservatively and never retry it.
    held = BOUNDS["compact"] if interrupted else 0
    history = cb.Acquisition(BOUNDS, total=STREAMS * H * TARGET * 0.12 - held, share=1)
    rng = random.Random(951)
    with (out / "live.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(
            [
                "stream",
                "input",
                "left",
                "right",
                "order",
                "policy",
                "profile",
                "status",
                "requests",
                "tokens",
                "wall_ms",
                "p95_ms",
                "utilization",
                "reward",
                "price",
                "remaining",
                "alerts",
            ]
        )

        def record(s, i, order, p, item):
            b = item.get("budget", {})
            writer.writerow(
                [
                    s,
                    i,
                    FAMILIES[i % 6],
                    FAMILIES[(i + 1) % 6],
                    order,
                    p,
                    *(
                        item[k]
                        for k in (
                            "profile",
                            "status",
                            "requests",
                            "tokens",
                            "wall_ms",
                            "p95_ms",
                            "utilization",
                            "reward",
                        )
                    ),
                    b.get("price"),
                    b.get("remaining"),
                    "|".join(item.get("risk", {}).get("alerts", [])),
                ]
            )
            file.flush()

        if interrupted:
            with interrupted.open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            if [r["input"] for r in rows] != ["0", "1", "2", "3"]:
                raise ValueError(
                    "expected the four settled rows from the interrupted collection"
                )
            for r in rows:
                if not history.reserve() or rng.choice(NAMES) != r["profile"]:
                    raise ValueError("history mismatch")
                writer.writerow(r.values())
                history.settle(
                    cb.LoggedAction(
                        "short-quiet", r["profile"], PROBS, float(r["reward"]), int(r["tokens"])
                    )
                )
            if rng.choice(NAMES) != "compact":
                raise ValueError("unexpected interrupted arm")
        for i in range(5 if interrupted else 0, 24):
            if not history.reserve():
                break
            a = rng.choice(NAMES)
            item, _ = await run(cb, client, model(cb, fixed=a), i, a, tasks=tasks(i))
            record(-1, i, 0, "log", item)
            history.settle(
                cb.LoggedAction("short-quiet", a, PROBS, item["reward"], item["cost"])
            )
        print("History", len(history.log), history.spent, flush=True)
        for s in range(STREAMS):
            arms = {
                p: (lib, learner(lib, history.log, (history.spent + held) / STREAMS))
                for p, lib in (("v08", old), ("full", cb))
            }
            pairs = [("v08", "full"), ("full", "v08")] * (H // 2)
            random.Random(990 + s).shuffle(pairs)
            for step, pair in enumerate(pairs):
                i = 100 + s * H + step
                for order, p in enumerate(pair, 1):
                    lib, scheduler = arms[p]
                    item, trace = await run(lib, client, scheduler, i, tasks=tasks(i))
                    record(s, i, order, p, item)
                    if p == "full":
                        (out / "live.json").write_text(
                            json.dumps(trace, indent=2), encoding="utf-8"
                        )
            print("Completed", s + 1, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live-key-file", type=Path, required=True)
    parser.add_argument("--interrupted-history", type=Path)
    args = parser.parse_args()
    asyncio.run(collect(args.out, args.live_key_file, args.interrupted_history))
