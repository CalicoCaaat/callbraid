"""Compare a streaming learner with the released v0.5 scheduler on each fixed option."""

import argparse
import asyncio
import csv
import json
import random
import statistics
import time
from dataclasses import replace
from pathlib import Path

import callbraid as cb
from callbraid.crew_demo import EXPECTED, ROLES, inventory_team
from callbraid.learning_demo import learner, synthetic, verified
from callbraid.optimize import measure

from .teams import baseline

BASE = "04760c5e0c801f772dae1ba633a509ef47380efc"
SCENES = ("speed", "budget", "limited", "shift")
FIELDS = "scenario stream step slot policy profile reason elapsed_ms wall_ms p95_ms requests tokens cost utilization reward status".split()


def flash_learner():
    mapping = {r: "brief-" + r for r in ROLES}
    return cb.OnlineScheduler(
        [cb.Profile("default"), cb.Profile("brief", routes=mapping)],
        objective=cb.Objective(
            0.2, 0.1, 0.65, 0.05, wall_ms=1000, p95_ms=600, cost_target=100, per_request=0
        ),
        metered=(*ROLES, *mapping.values()),
        discount=0.9,
        exploration=0.05,
    )


def flash_work(lib, client):
    jobs, roles, caps = inventory_team(client)
    brief = inventory_team(client, compact=True)[1]

    def bind(role, prefix):
        async def handle(name, parents):
            result = await role.handle(name, parents)
            return lib.Session(result.answer, result.trace, result.stop_reason)

        return lib.Specialist(prefix + role.name, handle, role.pool)

    return jobs, [bind(r, "") for r in roles] + [bind(r, "brief-") for r in brief], caps


def check_live(values):
    return {k: int(v) for k, v in values.items()} == EXPECTED


async def trial(old, scene, seed, step, optimizer, policy, history, client):
    online = policy == "online"
    lib = cb if online else old
    live = client is not None
    capacity = 2 if scene == "limited" or (scene == "shift" and step > 8) else 6
    tasks, roles, caps = flash_work(lib, client) if live else synthetic(lib, seed, capacity)
    workers = 3 if live else 6
    verify = check_live if live else verified
    args = dict(
        workers=workers,
        scope=scene,
        capacities=caps,
        policy=lib.Predictive(
            history=history[-3:],
            start=workers,
            targets_ms={} if live else {"work": 55},
            confidence=lib.Confidence(),
        ),
    )
    if not online:
        profile = next(p for p in optimizer.profiles if p.name == policy)
        tasks = [replace(t, agent=profile.routes.get(t.agent, t.agent)) for t in tasks]
        args["capacities"] = {**caps, **profile.limits}
    start = time.perf_counter()
    if online:
        result = await optimizer.run(tasks, roles, **args, verify=verify)
        report = result.trace["team"]["learning"]
    else:
        result = await old.run_team(tasks, roles, **args)
        wall = (time.perf_counter() - start) * 1000
        report = dict(
            profile=policy,
            reason="fixed",
            **measure(
                result,
                optimizer.objective,
                wall,
                workers,
                optimizer.metered,
                result.ok and verify(result.values),
            ),
        )
    elapsed = (time.perf_counter() - start) * 1000
    if not result.ok or report["status"] != "ok" or not verify(result.values):
        raise RuntimeError(f"{scene} / {policy} validation failed")
    if live and report["requests"] != 4:
        raise RuntimeError("unexpected live request count")
    cb.analyze(result.trace)
    history.append(result.trace)
    return {k: round(elapsed, 4) if k == "elapsed_ms" else report[k] for k in FIELDS[5:]}


async def compare(out, key):
    old = baseline(BASE, "cb_v05")
    client = cb.ChatClient.deepseek(key_file=key, max_tokens=64) if key else None
    out.mkdir(exist_ok=True, parents=True)
    with (out / "runs.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for scene in ("flash",) if client else SCENES:
            for stream in range(1, 2 if client else 4):
                optimizer = (
                    flash_learner()
                    if client
                    else learner(scene if scene in ("speed", "budget") else "balanced")
                )
                history = {p.name: [] for p in optimizer.profiles}
                history["online"] = []
                for step in range(1, 7 if client else 17):
                    seed = 11000 + stream * 100 + step
                    order = list(history)
                    if client:
                        order = order[(step - 1) % 3 :] + order[: (step - 1) % 3]
                    else:
                        random.Random(seed + 900).shuffle(order)
                    for slot, policy in enumerate(order, 1):
                        stats = await trial(
                            old, scene, seed, step, optimizer, policy, history[policy], client
                        )
                        writer.writerow(
                            dict(
                                scenario=scene,
                                stream=stream,
                                step=step,
                                slot=slot,
                                policy=policy,
                                **stats,
                            )
                        )
                        f.flush()
                    if client:
                        print("live", step, flush=True)
                print(scene, stream, flush=True)
                if stream == 1:
                    (out / f"{scene}.json").write_text(
                        json.dumps(history["online"][-1], indent=2), encoding="utf-8"
                    )


def summary(path):
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for scene in dict.fromkeys(r["scenario"] for r in rows):
        data = [r for r in rows if r["scenario"] == scene]
        for policy in sorted({r["policy"] for r in data}):
            group = [r for r in data if r["policy"] == policy]
            print(
                scene,
                policy,
                len(group),
                {
                    k: round(statistics.mean(float(r[k]) for r in group), 4)
                    for k in (
                        "elapsed_ms",
                        "p95_ms",
                        "tokens",
                        "requests",
                        "utilization",
                        "reward",
                    )
                },
            )
        print(
            "choices",
            [
                " ".join(
                    r["profile"][0]
                    for r in data
                    if r["stream"] == s and r["policy"] == "online"
                )
                for s in sorted({r["stream"] for r in data})
            ],
        )
    print(
        "requests",
        sum(int(r["requests"]) for r in rows),
        "tokens",
        sum(int(r["tokens"]) for r in rows),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--live-key-file", type=Path, help="Paid: 72 DeepSeek calls on a complete run"
    )
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    if not args.summary:
        asyncio.run(compare(args.out, args.live_key_file))
    summary(args.out / "runs.csv")


if __name__ == "__main__":
    main()
