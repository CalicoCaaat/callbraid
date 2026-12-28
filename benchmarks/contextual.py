"""Paired v0.6 comparison and four leave-one-out ablations. Offline by default."""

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
from callbraid.learning_demo import METERED, ROUTES, synthetic, verified

from .online import check_live, flash_work
from .teams import baseline

BASE = "f4f5f455e247a3e788780f302b8ae6a36270120c"
SCENES = ("mixed", "size", "reverse", "steady")
POLICIES = ("v06", "full", "no_context", "no_guard", "no_transfer", "no_pareto")
FIELDS = "scenario stream step slot policy profile bucket signal reason gate probes prior rejected blocked front candidates elapsed_ms p95_ms cost tokens requests utilization reward status".split()


def model(lib, policy, live):
    if live:
        mapping = {r: "brief-" + r for r in ("North", "South", "Holds", "Planner")}
        profiles = [lib.Profile("default"), lib.Profile("brief", routes=mapping)]
        objective = lib.Objective(
            0.20, 0.10, 0.65, 0.05, wall_ms=1000, p95_ms=600, cost_target=100
        )
        metered = tuple(mapping) + tuple(mapping.values())
    else:
        profiles = [
            lib.Profile("default"),
            lib.Profile("paced", limits={"work": 2}),
            lib.Profile("economy", routes=ROUTES),
        ]
        objective = lib.Objective(
            0.35, 0.30, 0.30, 0.05, wall_ms=100, p95_ms=40, cost_target=1000, per_request=20
        )
        metered = METERED
    args = dict(objective=objective, metered=metered, discount=0.85, exploration=0.075)
    if policy == "v06":
        return lib.OnlineScheduler(profiles, **args)
    return lib.ContextualScheduler(
        profiles,
        **args,
        use_context=policy != "no_context",
        use_transfer=policy != "no_transfer",
        use_pareto=policy not in ("no_pareto", "train"),
        guardrails=None
        if policy in ("no_guard", "train")
        else lib.Guardrails(probe_share=0.4, max_slowdown=2.5),
    )


def condition(scene, high, train):
    large = high and scene == "size"
    busy = high and scene in ("mixed", "reverse")
    congested = not busy if train and scene == "reverse" else busy
    return large, busy, 2 if congested else 6


def workload(lib, seed, capacity, large):
    tasks, roles, caps = synthetic(lib, seed, capacity)
    if large:

        def longer(handler):
            async def work(name, parents):
                result = await handler(name, parents)
                result.trace["turns"][0]["prompt_tokens"] += 1536
                return result

            return work

        roles = [
            replace(r, handle=longer(r.handle)) if r.name in ("left", "right") else r
            for r in roles
        ]
    return tasks, roles, caps


async def execute(lib, learner, scene, step, seed, high, history, train, client):
    live = client is not None
    large, busy, capacity = condition(scene, high, train)
    jobs, roles, caps = (
        flash_work(lib, client) if live else workload(lib, seed, capacity, large)
    )
    workers = 3 if live else 6
    args = dict(
        scope="source" if train else "target",
        workers=workers,
        capacities=caps,
        verify=check_live if live else verified,
        policy=lib.Predictive(
            start=workers,
            history=history[-3:],
            confidence=lib.Confidence(),
            targets_ms={} if live else {"work": 55},
        ),
    )
    if lib is cb:
        args["context"] = cb.Context(
            1695 if large else 159, 0.8 if busy else 0.2, None if train else "source"
        )
    start = time.perf_counter()
    result = await learner.run(jobs, roles, **args)
    elapsed = (time.perf_counter() - start) * 1000
    item = result.trace["team"]["learning"]
    if not result.ok or item["status"] != "ok" or not args["verify"](result.values):
        raise RuntimeError("incorrect or unmetered result")
    if live and item["requests"] != 4:
        raise RuntimeError("unexpected usage")
    cb.analyze(result.trace)
    history.append(result.trace)
    d = item.get("decision", {})
    return dict(
        profile=item["profile"],
        bucket=d.get("bucket", "pooled"),
        signal="long" if large else "busy" if busy else "quiet",
        reason=item["reason"],
        gate=d.get("gate", "none"),
        probes=d.get("probes", ""),
        prior=int(bool(d.get("priors"))),
        rejected=int(d.get("rejected", False)),
        blocked=len(d.get("blocked", [])),
        front="|".join(d.get("front", [])),
        candidates=len(d.get("points", {})),
        elapsed_ms=round(elapsed, 4),
        **{k: item[k] for k in FIELDS[FIELDS.index("p95_ms") :]},
    )


async def compare(out, key):
    old = baseline(BASE, "cb_v06")
    client = cb.ChatClient.deepseek(key_file=key, max_tokens=64) if key else None
    live = bool(client)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "runs.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()

        def record(scene, stream, step, slot, policy, stats):
            writer.writerow(
                dict(
                    scenario=scene, stream=stream, step=step, slot=slot, policy=policy, **stats
                )
            )
            f.flush()

        for scene in ("flash",) if live else SCENES:
            for stream in range(1, 2 if live else 4):
                teacher = model(cb, "train", live)
                training = []
                signals = [False] if scene in ("steady", "flash") else [False, True]
                for signal in signals:
                    for _ in range(2 if live else 3):
                        step = len(training) + 1
                        stats = await execute(
                            cb,
                            teacher,
                            scene,
                            step,
                            22000 + 100 * stream + step,
                            signal,
                            training,
                            True,
                            client,
                        )
                        record(scene, stream, step, 0, "train", stats)
                learners = {}
                histories = {}
                for p in ("v06", "full") if live else POLICIES:
                    learners[p] = model(old if p == "v06" else cb, p, live)
                    if p not in ("v06", "no_transfer"):
                        learners[p].restore(teacher.snapshot())
                    histories[p] = []
                order_signals = [False, True] * 8
                random.Random(7300 + stream).shuffle(order_signals)
                for step in range(1, 7 if live else 17):
                    seed = 33000 + 100 * stream + step
                    order = list(learners)
                    if not live:
                        random.Random(seed + 1000).shuffle(order)
                    elif step % 2 == 0:
                        order.reverse()
                    for slot, p in enumerate(order, 1):
                        stats = await execute(
                            old if p == "v06" else cb,
                            learners[p],
                            scene,
                            step,
                            seed,
                            order_signals[step - 1] and len(signals) > 1,
                            histories[p],
                            False,
                            client,
                        )
                        record(scene, stream, step, slot, p, stats)
                if stream == 1:
                    (out / f"{scene}.json").write_text(
                        json.dumps(histories["full"][-1], indent=2), encoding="utf-8"
                    )
                print(scene, stream, flush=True)


def paired_summary(rows):
    """Compare matched target rows without treating repeated rounds as independent."""

    def key(r):
        return r["scenario"], r["stream"], r["step"]

    full = {key(r): r for r in rows if r["policy"] == "full"}
    print(
        "Policy | runs | mean wall | mean P95 | mean cost | reward | full minus policy | probes"
    )
    for policy in POLICIES:
        group = [r for r in rows if r["policy"] == policy]
        if not group:
            continue
        if {key(r) for r in group} != set(full) or len(group) != len(full):
            raise ValueError("unpaired trial matrix")
        diff = [float(full[key(r)]["reward"]) - float(r["reward"]) for r in group]
        print(
            policy,
            len(group),
            *[
                round(statistics.mean(float(r[k]) for r in group), 5)
                for k in ("elapsed_ms", "p95_ms", "cost", "reward")
            ],
            round(statistics.mean(diff), 5),
            sum(r["reason"] == "explore" for r in group),
        )
    for policy in ("v06", "full", "train"):
        group = [r for r in rows if r["policy"] == policy]
        print(
            policy,
            "total ms",
            round(sum(float(r["elapsed_ms"]) for r in group), 2),
            "tokens",
            sum(int(r["tokens"]) for r in group),
        )


def summary(path):
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    print("Scenario | policy | runs | wall ms | P95 ms | tokens | cost | occupancy | reward")
    for scene in dict.fromkeys(r["scenario"] for r in rows):
        for p in ("train", *POLICIES):
            group = [r for r in rows if r["scenario"] == scene and r["policy"] == p]
            if group:
                print(
                    scene,
                    p,
                    len(group),
                    *[
                        round(statistics.mean(float(r[k]) for r in group), 4)
                        for k in (
                            "elapsed_ms",
                            "p95_ms",
                            "tokens",
                            "cost",
                            "utilization",
                            "reward",
                        )
                    ],
                )
    paired_summary(rows)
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
        "--live-key-file", type=Path, help="paid: 56 DeepSeek requests when complete"
    )
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    if not args.summary:
        asyncio.run(compare(args.out, args.live_key_file))
    summary(args.out / "runs.csv")


if __name__ == "__main__":
    main()
