"""Paired finite-horizon policy simulation. No model calls or real-time sleeps."""

import argparse
import csv
import random
from pathlib import Path
from statistics import fmean

import callbraid as cb

from .budget_live import BASE
from .teams import baseline

SCENES = ("stationary", "burst", "shift")
BOUNDS = dict(cheap=480, mixed=1110, fast=1740)
ACTIONS = tuple(BOUNDS)
PROBS = dict.fromkeys(ACTIONS, 1 / 3)
H = 48
SEEDS = 40
POLICIES = (
    "v07",
    "full",
    *ACTIONS,
    "uniform",
    "epsilon",
    "ucb",
    "affordable",
    "reserve_only",  # supplementary matched-budget control
    "no_price",
    "no_log",
    "no_reserve",
    "tight",
    "loose",
)
METRICS = ("tokens", "wall_ms", "p95_ms", "reward", "quality", "breach")


def objective(lib):
    return lib.Objective(0.65, 0.20, 0.10, 0.05, wall_ms=120, p95_ms=40, cost_target=1000)


OBJ = objective(cb)


def outcomes(rng, busy, shift):
    """Three synchronous waves of four jobs each, then a 2 ms local join."""
    demand = rng.uniform(0.8, 1.2)
    quick = [rng.uniform(11, 17) * demand for _ in range(12)]
    # The first two jobs of each wave are compute-heavy on the cheap backend.
    slow = [rng.uniform(43, 55) * demand * (1 if i % 4 < 2 else 0.65) for i in range(12)]
    big = [rng.randint(115, 145) for _ in range(12)]
    small = [rng.randint(28, 40) for _ in range(12)]
    table = {}
    for name, workers in zip(ACTIONS, (0, 2, 4), strict=True):
        # When busy only two remote slots are available without contention.
        penalty = (36 if busy and workers > 2 else 0) + (50 if shift else 0)
        latencies = []
        cost = 0
        for i in range(12):
            remote = i % 4 < workers
            latencies.append(quick[i] + penalty if remote else slow[i])
            cost += big[i] if remote else small[i]
        wall = sum(max(latencies[i : i + 4]) for i in range(0, 12, 4)) + 2
        row = dict(
            tokens=cost,
            cost=cost,
            wall_ms=wall,
            p95_ms=max(latencies),
            utilization=(sum(latencies) + 2) / (4 * wall),
            status="ok",
        )
        row["reward"] = OBJ.score(row)
        table[name] = row
    return table


def bucket(busy):
    return "short-busy" if busy else "short-quiet"


def historical(seed, writer):
    rng = random.Random(seed)
    behavior = random.Random(seed + 100000)
    log = []
    reference = []
    policy = {bucket(False): "fast", bucket(True): "mixed"}
    for i in range(120):
        busy = i % 2 == 1
        b = bucket(busy)
        table = outcomes(rng, busy, False)
        action = behavior.choice(ACTIONS)
        y = table[action]
        reference.append(table[policy[b]])
        log.append(cb.LoggedAction(b, action, PROBS, y["reward"], y["cost"]))
        writer.writerow([seed, i, b, action, PROBS[action], y["reward"], y["cost"]])
    result = cb.evaluate(log, policy)
    audit = dict(
        seed=seed,
        ess=result.ess,
        max_weight=result.max_weight,
        logging_tokens=sum(r.cost for r in log),
    )
    for field in ("reward", "cost"):
        audit[field] = fmean(r[field] for r in reference)
        for method in ("ips", "snips", "dr"):
            audit[field + "_" + method] = getattr(getattr(result, field), method)
    return log, audit


def learner(lib, p, log, target):
    profiles = [lib.Profile(a) for a in ACTIONS]
    if p == "v07":
        return lib.ContextualScheduler(profiles, objective=objective(lib))
    if p == "ucb":
        return lib.OnlineScheduler(profiles, objective=objective(lib))
    return lib.BudgetedScheduler(
        profiles,
        objective=objective(lib),
        bounds=BOUNDS,
        horizon=H,
        target=target,
        log=() if p in ("no_log", "reserve_only") else log,
        step_size=0 if p in ("no_price", "reserve_only") else 0.12,
        reserve=p != "no_reserve",
    )


def stream(lib, p, seed, scene, block, history, world, writer):
    rng = random.Random(seed + 200000)
    target = {"tight": 750, "loose": 1250}.get(p, 1000)
    simple = p in (*ACTIONS, "uniform", "epsilon", "affordable")
    scheduler = None if simple else learner(lib, p, history, target)
    rewards = {a: [] for a in ACTIONS}
    rows = []
    spent = 0
    for i, (busy, table) in enumerate(world):
        price = None
        if scheduler:
            context = None if p == "ucb" else lib.Context(pressure=int(busy))
            index, reason, d = scheduler._decide(str, "test", context)
            action = ACTIONS[index]
        elif p in ACTIONS:
            action = reason = p
        elif p == "uniform" or (p == "epsilon" and i >= len(ACTIONS) and rng.random() < 0.1):
            action = rng.choice(ACTIONS)
            reason = "random"
        else:
            options = [
                a
                for a in ACTIONS
                if p != "affordable"
                or spent + BOUNDS[a] + (H - i - 1) * BOUNDS["cheap"] <= target * H
            ]
            action = max(
                options, key=lambda a: fmean(rewards[a]) if rewards[a] else float("inf")
            )
            reason = "greedy"
        result = table[action]
        if scheduler:
            update = scheduler._update(d, index, result)
            price = update.get("budget", {}).get("price")
        spent += result["cost"]
        rewards[action].append(result["reward"])
        rows.append(result)
        writer.writerow(
            [
                scene,
                block,
                p,
                i,
                bucket(busy),
                action,
                reason,
                price,
                spent,
                *(result[k] for k in METRICS[:4]),
            ]
        )
    return dict(
        scene=scene,
        block=block,
        policy=p,
        target=target,
        **{k: fmean(r[k] for r in rows) for k in METRICS[:4]},
        quality=fmean(r["status"] == "ok" for r in rows),
        breach=int(spent > target * H),
        **{a: len(y) for a, y in rewards.items()},
    )


def save(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(out):
    old = baseline(BASE, "cb_v07")
    out.mkdir(parents=True, exist_ok=True)
    scores = []
    audits = []
    with (
        (out / "rounds.csv").open("w", newline="", encoding="utf-8") as rounds,
        (out / "history.csv").open("w", newline="", encoding="utf-8") as history,
    ):
        writer = csv.writer(rounds, lineterminator="\n")
        writer.writerow(
            [
                "scene",
                "block",
                "policy",
                "round",
                "bucket",
                "action",
                "reason",
                "price",
                "spent",
                *METRICS[:4],
            ]
        )
        logs = csv.writer(history, lineterminator="\n")
        logs.writerow(["seed", "round", "bucket", "action", "probability", "reward", "cost"])
        for j, scene in enumerate(SCENES):
            for block in range(SEEDS):
                seed = 1000 * j + block
                log, audit = historical(seed, logs)
                audits.append(audit)
                rng = random.Random(seed + 50000)
                world = []
                for i in range(H):
                    busy = (i % 16 >= 6) if scene == "burst" else rng.random() < 0.25
                    world.append((busy, outcomes(rng, busy, scene == "shift" and i >= H // 2)))
                for p in POLICIES:
                    scores.append(
                        stream(
                            old if p == "v07" else cb, p, seed, scene, block, log, world, writer
                        )
                    )
            print(scene, flush=True)
    save(out / "streams.csv", scores)
    save(out / "ope.csv", audits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("out/budget-study"))
    run(parser.parse_args().out)
