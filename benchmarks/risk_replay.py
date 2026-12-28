"""Post-hoc sensitivity analysis. Default replay is offline."""

import argparse
import asyncio
import csv
import random
from pathlib import Path

import callbraid as cb

from .budget import save
from .budget_live import NAMES, PROBS, model, run
from .budget_stats import read
from .risk import summary
from .risk_live import BASE, BOUNDS, STREAMS, TARGET, H, learner, tasks
from .risk_stats import DATA
from .teams import baseline


def missing(live):
    seen = {(int(r["input"]), r["profile"]) for r in live}
    items = [(i, p) for i in range(100, 100 + H * STREAMS) for p in NAMES if (i, p) not in seen]
    random.Random(956).shuffle(items)
    return items


async def supplement(live, out, key):
    items = missing(live)
    if len(items) != 118:
        raise ValueError("only supplement the published live set")
    client = cb.ChatClient.deepseek(key_file=key, max_tokens=12)
    fields = [
        "profile",
        "status",
        "requests",
        "tokens",
        "wall_ms",
        "p95_ms",
        "utilization",
        "reward",
    ]
    with out.open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["input", *fields])
        for n, (i, a) in enumerate(items):
            y, _ = await run(cb, client, model(cb, fixed=a), i, a, tasks=tasks(i))
            writer.writerow([i, *(y[k] for k in fields)])
            f.flush()
            if n % 20 == 19:
                print(n + 1, flush=True)


def replay(path, out):
    live = read(path / "live.csv")
    extra = read(path / "supplement.csv")
    if [(int(r["input"]), r["profile"]) for r in extra] != missing(live):
        raise ValueError("incomplete action table")
    history = [
        cb.LoggedAction(
            "short-quiet", r["profile"], PROBS, float(r["reward"]), int(r["tokens"])
        )
        for r in live
        if r["policy"] == "log"
    ]
    interrupted = not any(r["input"] == "4" for r in live)
    total = sum(x.cost for x in history) + (BOUNDS["compact"] if interrupted else 0)
    old = baseline(BASE, "cb_v08")
    results = []
    for replicate in ("first", "last"):
        table = {}
        for r in [*live, *extra]:
            key = int(r["input"]), r["profile"]
            if key in table and replicate == "first":
                continue
            table[key] = dict(
                status=r["status"],
                tokens=int(r["tokens"]),
                cost=int(r["tokens"]),
                **{k: float(r[k]) for k in ("reward", "wall_ms", "p95_ms", "utilization")},
            )
        for horizon in (10, 30, 120):
            count = H * STREAMS // horizon
            charge = total / count
            for s in range(count):
                for p, cfg in dict(
                    v08={},
                    full={},
                    no_td=dict(blend=0),
                    fixed_step=dict(adaptive=False),
                    no_bayes=dict(bayesian=False),
                    no_tail=dict(tail=False),
                    unpriced_log={},
                ).items():
                    lib = old if p == "v08" else cb
                    scheduler = learner(
                        lib,
                        history,
                        0 if p == "unpriced_log" else charge,
                        horizon=horizon,
                        config=cb.RiskPolicy(tail_ms=1800, **cfg),
                    )
                    rows = []
                    actions = ""
                    for i in range(100 + s * horizon, 100 + (s + 1) * horizon):
                        idx, _, d = scheduler._decide(str, "records", lib.Context())
                        y = table[i, NAMES[idx]]
                        scheduler._update(d, idx, y)
                        rows.append(y)
                        actions += str(idx)
                    results.append(
                        dict(
                            replicate=replicate,
                            horizon=horizon,
                            stream=s,
                            policy=p,
                            actions=actions,
                            **summary(rows, charge, horizon * TARGET),
                        )
                    )
    save(out, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--live-key-file", type=Path, help="paid supplementary study, 236 requests"
    )
    args = parser.parse_args()
    if args.live_key_file:
        asyncio.run(supplement(read(args.data / "live.csv"), args.out, args.live_key_file))
    else:
        replay(args.data, args.out)
