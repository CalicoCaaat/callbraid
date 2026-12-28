"""Opt-in matched DeepSeek check. A complete run makes 80 paid requests."""

import argparse
import asyncio
import csv
import json
import random
from pathlib import Path

import callbraid as cb

from .teams import baseline

BASE = "6f7b4c76ed03e3ebfce10289d2ea44d760e2060e"
NAMES = ("compact", "parallel")
BOUNDS = dict(compact=88, parallel=216)
TARGET = 94
PROBS = dict.fromkeys(NAMES, 0.5)


def model(lib, log=None, fixed=None):
    profiles = [lib.Profile("compact"), lib.Profile("parallel", routes={"brief": "detail"})]
    kwargs = dict(
        objective=lib.Objective(
            0.65, 0.20, 0.10, 0.05, wall_ms=1800, p95_ms=1000, cost_target=TARGET
        ),
        metered=("brief", "detail"),
    )
    if fixed is not None:
        return lib.ContextualScheduler([lib.Profile(fixed)], **kwargs)
    if log is None:
        return lib.ContextualScheduler(profiles, **kwargs)
    return lib.BudgetedScheduler(
        profiles, log=log, bounds=BOUNDS, horizon=12, target=TARGET, **kwargs
    )


def questions(i):
    x = 17 + i
    return [
        (f"{x} + {i + 4} = ? Integer only.", str(x + i + 4)),
        (f"ID only from 'ID={200 + x}, qty={i}'.", str(200 + x)),
        (f"Classify {x} as odd or even. One word.", "odd" if x % 2 else "even"),
    ]


async def run(lib, client, scheduler, i, fixed=None, *, tasks=None):
    if tasks is None:
        tasks = {name: questions(i)[(i + j) % 3] for j, name in enumerate(("left", "right"))}

    def bind(role):
        async def handler(name, values):
            if role == "merge":
                return "|".join(values[k].strip().lower() for k in tasks)
            prompt = tasks[name][0]
            if role == "detail":
                prompt = (
                    "You are a data processing specialist working on one field of a record. "
                    "Read the exact instruction below. Return just the requested answer. "
                    "Do not include labels, extra punctuation, markdown, units, or explanations. "
                    "Your output is parsed by a strict downstream validator.\n" + prompt
                )
            response = None

            async def observe(messages, tools):
                nonlocal response
                response = await client(messages, tools)
                return response

            try:
                return await lib.agent(
                    prompt, model=observe, tools=[], handlers={}, max_requests=1
                )
            except lib.ChatError:
                # A provider can bill truncated output. Preserve counters as a failed session.
                if (
                    response
                    and response.get("choices")
                    and response["choices"][0].get("finish_reason") == "length"
                ):
                    usage = response.get("usage") or {}
                    return lib.Session(
                        None,
                        {
                            "turns": [
                                {
                                    k: usage.get(k)
                                    for k in ("prompt_tokens", "completion_tokens")
                                }
                            ]
                        },
                        "length",
                    )
                raise

        return lib.Specialist(role, handler, role)

    role = "detail" if fixed == "parallel" else "brief"
    jobs = [lib.Task(name, role) for name in tasks] + [lib.Task("join", "merge", tuple(tasks))]
    expected = "|".join(v[1] for v in tasks.values())
    result = await scheduler.run(
        jobs,
        [bind(r) for r in ("brief", "detail", "merge")],
        scope="records",
        workers=2,
        capacities=dict(brief=1, detail=2, merge=1),
        policy=lib.Predictive(start=2),
        verify=lambda v: v["join"] == expected,
        title="Record validation / DeepSeek Flash",
    )
    item = result.trace["team"]["learning"]
    if item["requests"] != 2 or item["tokens"] is None:
        raise RuntimeError("missing provider usage")
    return item, result.trace


async def collect(out, key):
    old = baseline(BASE, "cb_v07")
    client = cb.ChatClient.deepseek(key_file=key, max_tokens=12)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(810)
    log = []
    with (out / "live.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(
            [
                "input",
                "order",
                "policy",
                "profile",
                "probability",
                "status",
                "requests",
                "tokens",
                "wall_ms",
                "p95_ms",
                "utilization",
                "reward",
                "price",
                "remaining",
            ]
        )

        def record(i, order, policy, item):
            budget = item.get("budget", {})
            writer.writerow(
                [
                    i,
                    order,
                    policy,
                    item["profile"],
                    0.5 if policy == "log" else 1,
                    *(
                        item[k]
                        for k in (
                            "status",
                            "requests",
                            "tokens",
                            "wall_ms",
                            "p95_ms",
                            "utilization",
                            "reward",
                        )
                    ),
                    budget.get("price"),
                    budget.get("remaining"),
                ]
            )
            file.flush()
            print(i, policy, item["profile"], item["tokens"], item["status"], flush=True)

        for i in range(16):
            name = rng.choice(NAMES)
            item, _ = await run(cb, client, model(cb, fixed=name), i, name)
            record(i, 0, "log", item)
            log.append(
                cb.LoggedAction("short-quiet", name, PROBS, item["reward"], item["cost"])
            )
        policies = {"v07": (old, model(old)), "full": (cb, model(cb, log=log))}
        orders = [("v07", "full"), ("full", "v07")] * 6
        random.Random(808).shuffle(orders)
        for i, pair in enumerate(orders, 16):
            for order, p in enumerate(pair, 1):
                lib, scheduler = policies[p]
                item, trace = await run(lib, client, scheduler, i)
                record(i, order, p, item)
                if p == "full":
                    (out / "live.json").write_text(
                        json.dumps(trace, indent=2), encoding="utf-8"
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live-key-file", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(collect(args.out, args.live_key_file))
