"""Matched v0.4.0 and v0.5.0 trials. Network billing requires --live-key-file."""

import argparse
import asyncio
import csv
import json
import math
import random
import statistics
import time
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import callbraid as cb
from callbraid.cluster_demo import workers, workload
from callbraid.crew_demo import EXPECTED

from .teams import baseline

BASE = "bbbf735c544a3ee66f492c2f4c411cf0a1e52559"
SCENES = ("stable", "aged", "surprise", "rebound", "skew")
FIELDS = "scenario repeat slot policy elapsed_ms p95_ms late tasks west east requests tokens fallbacks".split()


def synthetic(scene, seed, train):
    randomizer = random.Random(seed)
    delays = [randomizer.randint(16, 24) for _ in range(48)]
    active = started = 0

    async def call(name, parents):
        nonlocal active, started
        if name == "sum":
            return sum(parents.values())
        batch = started
        started += 1
        capacity = 6
        if not train and (
            scene in ("aged", "surprise") or (scene == "rebound" and 12 <= batch < 26)
        ):
            capacity = 2
        active += 1
        try:
            await asyncio.sleep((delays[int(name)] + 50 * max(0, active - capacity)) / 1000)
            return 1
        finally:
            active -= 1

    jobs = [cb.Task(str(i), "fetch") for i in range(48)]
    jobs.append(cb.Task("sum", "merge", tuple(j.name for j in jobs)))
    return (
        jobs,
        [cb.Specialist("fetch", call, "api"), cb.Specialist("merge", call, "cpu")],
        {"api": 6, "cpu": 1},
    )


def static_routes(old, nodes, jobs, roles, counts):
    # v0.4 has no placement API. Attach a round-robin adapter to identical TCP workers.
    gates = {n.name: asyncio.Semaphore(n.slots) for n in nodes}
    routes = {}
    offset = Counter()
    for job in jobs:
        choices = [n for n in nodes if job.agent in n.roles]
        routes[job.name] = choices[offset[job.agent] % len(choices)]
        offset[job.agent] += 1

    def bind(role):
        async def invoke(name, inputs):
            node = routes[name]
            async with gates[node.name]:
                counts[node.name] += 1
                value = await node.call(role.name, name, inputs)
                if isinstance(value, cb.Session):
                    return old.Session(value.answer, value.trace, value.stop_reason)
                return value

        return old.Specialist(role.name, invoke, role.pool, role.resources)

    return [bind(r) for r in roles]


async def trial(old, scene, policy, seed, history, nodes, key):
    train = policy == "train"
    live = scene == "flash"
    legacy = policy == "v04"
    lib = old if legacy else cb
    jobs, roles, caps = workload(scene, key) if nodes else synthetic(scene, seed, train)
    counts = Counter()
    if legacy and nodes:
        roles = static_routes(old, nodes, jobs, roles, counts)
    args = dict(scope=scene, capacities=caps, workers=3 if live else (4 if nodes else 6))
    targets = {} if nodes else {"api": 55}
    if nodes and not legacy:
        args["nodes"] = nodes
    if not train:
        options = dict(history=history, targets_ms=targets)
        if not legacy:
            ages = (18000.0, 14400.0) if scene == "aged" else (60.0, 30.0)
            options["confidence"] = cb.Confidence(ages=ages)
        args["policy"] = lib.Predictive(**options)
    start = time.perf_counter()
    result = await lib.run_team(jobs, roles, **args)
    elapsed = (time.perf_counter() - start) * 1000
    if not result.ok:
        raise RuntimeError(f"{scene}: incomplete graph")
    if live:
        if {k: int(v) for k, v in result.values.items()} != EXPECTED:
            raise RuntimeError("wrong inventory")
    elif result.values[jobs[-1].name] != len(jobs) - 1:
        raise RuntimeError("incomplete join")
    trace = result.trace
    cb.analyze(trace)
    team = trace["team"]
    attempts = [a for row in trace["tools"] for a in row["attempts"]]
    spans = sorted(a["end"] - a["start"] for a in attempts)
    counts.update(a["node"] for a in attempts if "node" in a)
    usage = list(team["usage"].values())
    requests = sum(u["requests"] for u in usage)
    if live and requests != 4:
        raise RuntimeError("unexpected request count")
    return trace, dict(
        elapsed_ms=round(elapsed, 3),
        p95_ms=round(spans[math.ceil(0.95 * len(spans)) - 1], 3),
        tasks=len(jobs),
        late=sum(t > 55 for t in spans) if not nodes else "",
        west=counts["west"],
        east=counts["east"],
        requests=requests,
        tokens=sum(u["tokens"] for u in usage),
        fallbacks=sum(
            e["mode"] == "fallback"
            for g in team.get("confidence", {}).values()
            for e in g["events"]
        ),
    )


async def compare(out, key):
    old = baseline(BASE, "cb_v04")
    out.mkdir(parents=True, exist_ok=True)
    with (out / "runs.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for scene in ("flash",) if key else SCENES:
            with workers(scene, key) if scene in ("flash", "skew") else nullcontext() as nodes:
                history = []
                for i in range(0, 4 if key else 6):
                    order = ["train", "train"] if i == 0 else ["v04", "v05"]
                    if i % 2 == 0 and i:
                        order.reverse()
                    for slot, policy in enumerate(order, 1):
                        trace, stats = await trial(
                            old,
                            scene,
                            policy,
                            9300 + i if i else 5200 + slot,
                            history,
                            nodes,
                            key,
                        )
                        writer.writerow(
                            dict(scenario=scene, repeat=i, slot=slot, policy=policy, **stats)
                        )
                        f.flush()
                        if not i:
                            history.append(trace)
                        elif i == 1 and policy == "v05":
                            (out / f"{scene}.json").write_text(
                                json.dumps(trace, indent=2), encoding="utf-8"
                            )
                    print(scene, i, flush=True)


def summary(path):
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for scene in dict.fromkeys(r["scenario"] for r in rows):
        items = [r for r in rows if r["scenario"] == scene]

        def values(p, k, items=items):
            return [float(r[k]) for r in items if r["policy"] == p and r[k]]

        print(scene, "calibration", round(sum(values("train", "elapsed_ms")), 2))
        for k in ["elapsed_ms", "p95_ms", "late", "west", "east", "fallbacks"]:
            if values("v04", k):
                a, b = (statistics.median(values(p, k)) for p in ["v04", "v05"])
                print(k, a, b, round(100 * (b / a - 1), 1) if a else "-")
    print(
        "requests",
        sum(int(r["requests"]) for r in rows),
        "tokens",
        sum(int(r["tokens"]) for r in rows),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--live-key-file", type=Path, help="paid: 32 model requests on success")
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    if not args.summary:
        asyncio.run(compare(args.out, args.live_key_file))
    summary(args.out / "runs.csv")


if __name__ == "__main__":
    main()
