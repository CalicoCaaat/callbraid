"""Common-random-number, action-dependent test of the 0.9 scheduler."""

import argparse
import csv
import random
from dataclasses import replace
from pathlib import Path
from statistics import fmean

import callbraid as cb

from .budget import ACTIONS, BOUNDS, OBJ, PROBS, bucket, objective, outcomes, save
from .risk_live import BASE
from .teams import baseline

SCENES = ("stationary", "burst", "shift", "unreliable")
H = 64
TARGET = 1200
BLOCKS = 40
POLICIES = (
    "v08",
    "full",
    "no_td",
    "fixed_step",
    "no_bayes",
    "no_tail",
    "unpriced_log",
    "cold",
    "sunk",
    "cheap",
    "mixed",
    "v08_freeze",
    "v08_cold",
)
METRICS = ("reward", "cvar", "wall_ms", "quality", "tokens", "all_in", "breach")
CONFIG = cb.RiskPolicy()


def sample(rng, busy, shift, unreliable):
    table = outcomes(rng, busy, shift)
    for i, name in enumerate(ACTIONS):
        data = table[name]
        # A rare downstream stall, independent of result validity.
        if rng.random() < (0.005, 0.035, 0.13 if busy else 0.06)[i]:
            data["wall_ms"] += rng.uniform(130, 230)
        failure = (0.004, 0.015, 0.32 if unreliable else 0.045)[i]
        if rng.random() < failure:
            data["status"] = "invalid"
        data["reward"] = OBJ.score(data)
    return table


def historical(seed, writer):
    rng = random.Random(301000 + seed)
    policy = random.Random(401000 + seed)
    planner = cb.Acquisition(BOUNDS, total=TARGET * H, share=0.20)
    log = []
    for i in range(40):
        use = len(log) == len(planner.log) and planner.reserve()
        a = policy.choice(ACTIONS)
        busy = i % 2 == 1
        row = sample(rng, busy, False, False)[a]
        obs = cb.LoggedAction(bucket(busy), a, PROBS, row["reward"], row["tokens"])
        log.append(obs)
        if use:
            planner.settle(obs)
        writer.writerow([seed, i, obs.bucket, a, PROBS[a], obs.reward, obs.cost, int(use)])
    return planner.log, log


def build(lib, p, short, long):
    log = (
        long
        if p in ("sunk", "unpriced_log")
        else ()
        if p in ("cheap", "mixed", "cold", "v08_cold")
        else short
    )
    charge = 0 if p == "sunk" else sum(r.cost for r in log)
    if p in ("cheap", "mixed"):
        return None, 0
    opts = dict(
        profiles=[lib.Profile(a) for a in ACTIONS],
        bounds=BOUNDS,
        objective=objective(lib),
        horizon=H,
        min_ess=2,
        log=[lib.LoggedAction(r.bucket, r.action, PROBS, r.reward, r.cost) for r in log],
    )
    if p.startswith("v08"):
        return lib.BudgetedScheduler(
            target=(TARGET * H - charge) // H,
            step_size=0 if p == "v08_freeze" else 0.12,
            **opts,
        ), charge
    cfg = replace(
        CONFIG,
        adaptive=p != "fixed_step",
        blend=0 if p == "no_td" else CONFIG.blend,
        bayesian=p != "no_bayes",
        tail=p != "no_tail",
    )
    return lib.RiskScheduler(
        target=TARGET, history_cost=0 if p == "unpriced_log" else charge, risk=cfg, **opts
    ), charge


def summary(rows, charge, cap):
    times = [r["wall_ms"] for r in rows]
    tokens = sum(r["tokens"] for r in rows)
    return dict(
        reward=fmean(r["reward"] for r in rows),
        cvar=cb.cvar(times),
        wall_ms=fmean(times),
        quality=fmean(r["status"] == "ok" for r in rows),
        tokens=tokens / len(rows),
        all_in=(tokens + charge) / len(rows),
        breach=int(tokens + charge > cap),
        history=charge,
    )


def stream(lib, p, scene, block, world, logs, writer):
    scheduler, charge = build(lib, p, *logs)
    rows = []
    previous = None
    counts = dict.fromkeys(ACTIONS, 0)
    for i, (busy, table) in enumerate(world):
        price = step = flags = ""
        if scheduler:
            idx, reason, d = scheduler._decide(str, "stream", lib.Context(pressure=int(busy)))
            action = ACTIONS[idx]
        else:
            action = reason = p
        y = table[action].copy()
        # One-step queue carryover after a fully remote wave. Invisible at dispatch.
        if previous == "fast" and action != "cheap":
            y["wall_ms"] += 32 if busy else 14
            y["reward"] = OBJ.score(y)
        previous = action
        if scheduler:
            details = scheduler._update(d, idx, y)
            price = details["budget"]["price"]
            risk = details.get("risk", {})
            flags = "|".join(risk.get("blocked", []))
            step = risk.get("step", scheduler.step_size)
        rows.append(y)
        counts[action] += 1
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
                step,
                flags,
                y["status"],
                y["wall_ms"],
                y["tokens"],
                y["reward"],
            ]
        )
    return dict(
        scene=scene, block=block, policy=p, **summary(rows, charge, H * TARGET), **counts
    )


def run(out):
    old = baseline(BASE, "cb_v08")
    out.mkdir(parents=True, exist_ok=True)
    scores = []
    with (
        (out / "rounds.csv").open("w", encoding="utf-8", newline="") as f,
        (out / "history.csv").open("w", encoding="utf-8", newline="") as g,
    ):
        writer = csv.writer(f, lineterminator="\n")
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
                "step",
                "blocked",
                "status",
                "wall_ms",
                "tokens",
                "reward",
            ]
        )
        historical_writer = csv.writer(g, lineterminator="\n")
        historical_writer.writerow(
            [
                "seed",
                "round",
                "bucket",
                "profile",
                "probability",
                "reward",
                "tokens",
                "acquired",
            ]
        )
        for j, scene in enumerate(SCENES):
            for block in range(BLOCKS):
                seed = 1000 * j + block
                logs = historical(seed, historical_writer)
                rng = random.Random(501000 + seed)
                world = []
                for i in range(H):
                    busy = (i % 16 >= 6) if scene == "burst" else rng.random() < 0.25
                    world.append(
                        (
                            busy,
                            sample(
                                rng, busy, scene == "shift" and i >= 32, scene == "unreliable"
                            ),
                        )
                    )
                for p in POLICIES:
                    scores.append(
                        stream(
                            old if p.startswith("v08") else cb,
                            p,
                            scene,
                            block,
                            world,
                            logs,
                            writer,
                        )
                    )
            print(scene, flush=True)
    save(out / "streams.csv", scores)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("out/risk-study"))
    run(parser.parse_args().out)
