"""Compare v0.4 against the exact v0.3.0 scheduler. Network use is opt-in."""

import argparse
import asyncio
import csv
import importlib.util
import io
import json
import math
import random
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

from callbraid import ChatClient, Predictive, Specialist, Task, run_team
from callbraid.crew_demo import EXPECTED, inventory_team

BASE = "e30ec803406af26e79a7b1f34526b1eb8c72826d"
SCENARIOS = ("mixed", "pipeline", "weighted", "drift")
POLICIES = ("v03", "fixed", "cold", "warm")


def baseline(commit=BASE, alias="cb_v03"):
    """Read committed Python sources only. Never change the current working tree."""
    raw = subprocess.check_output(["git", "archive", "--format=zip", commit, "callbraid"])
    with tempfile.TemporaryDirectory() as temp, zipfile.ZipFile(io.BytesIO(raw)) as z:
        for path in z.namelist():
            if path.endswith(".py"):
                z.extract(path, temp)
        spec = importlib.util.spec_from_file_location(
            alias, Path(temp) / "callbraid" / "__init__.py"
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod


class Gate:
    """Give the legacy runner the same weighted secondary resource constraint."""

    def __init__(self, units):
        self.units = units
        self.cv = asyncio.Condition()

    @asynccontextmanager
    async def reserve(self, units):
        async with self.cv:
            await self.cv.wait_for(lambda: self.units >= units)
            self.units -= units
        try:
            yield
        finally:
            async with self.cv:
                self.units += units
                self.cv.notify_all()


def build(scenario, seed, training=False):
    """Synthetic CPU and service calls. Base delays are fixed per task ID."""
    rng = random.Random(seed)
    caps = {"service": 6, "cpu": 4}
    if scenario == "weighted":
        caps["memory"] = 5
    active = Counter()
    capacity = {"mixed": 3, "pipeline": 6, "weighted": 6, "drift": 6 if training else 2}[
        scenario
    ]
    jobs = [Task(f"fetch{i}", "Fetch") for i in range(18)]
    jobs += [Task(f"parse{i}", "Parse") for i in range(12)]
    if scenario == "pipeline":
        jobs += [Task(f"step{i}", "Review", (f"step{i - 1}",) if i else ()) for i in range(7)]
    jobs.append(Task("join", "Merge", tuple(j.name for j in jobs)))
    delays = {j.name: rng.randint(16, 24) + (22 if j.agent == "Review" else 0) for j in jobs}

    def handler(pool):
        async def work(name, inputs):
            active[pool] += 1
            try:
                extra = max(0, active[pool] - capacity) if pool == "service" else 0
                await asyncio.sleep((delays[name] + 50 * extra) / 1000)
                return len(inputs) if name == "join" else 1
            finally:
                active[pool] -= 1

        return work

    roles = []
    for role in ("Fetch", "Parse", "Review", "Merge"):
        pool = "service" if role == "Fetch" else "cpu"
        weights = {"memory": 2 if role == "Fetch" else 1} if scenario == "weighted" else {}
        roles.append(Specialist(role, handler(pool), pool, weights))
    return jobs, roles, caps


async def trial(old, scenario, policy, seed, history, client=None, calibration=None):
    live = client is not None
    jobs, roles, caps = (
        inventory_team(client) if live else build(scenario, seed, calibration is not None)
    )
    if calibration is not None and not live:
        caps["service"] = calibration
    workers = 3 if live else 8
    scope = "stock-flash" if live else scenario
    targets = {} if live else {"service": 55, "cpu": 55}
    usage = []
    if policy == "v03":
        # Baseline permits one pool per tool. The wrapper enforces any extra memory budget.
        gate = Gate(caps.get("memory", 0))
        members = {r.name: r for r in roles}

        def bind(task):
            role = members[task.agent]

            async def invoke(inputs):
                if role.resources:
                    async with gate.reserve(role.resources["memory"]):
                        return await role.handle(task.name, inputs)
                value = await role.handle(task.name, inputs)
                if live:
                    usage.extend(
                        t["prompt_tokens"] + t["completion_tokens"]
                        for t in value.trace["turns"]
                    )
                    return value.answer
                return value

            return old.Tool(task.name, invoke, task.needs, role.pool)

        tools = [bind(task) for task in jobs]
        kwargs = dict(
            workers=workers,
            limits=caps,
            adaptive=old.Adaptive(start=2, target_ms=None if live else 55),
        )
        start = time.perf_counter()
        result = await old.run(tools, **kwargs)
    else:
        config = (
            None
            if policy == "fixed"
            else Predictive(history=history if policy == "warm" else (), targets_ms=targets)
        )
        start = time.perf_counter()
        result = await run_team(
            jobs,
            roles,
            capacities=caps,
            scope=scope,
            workers=workers,
            title=f"{scenario} / {policy}",
            policy=config,
        )
    wall = (time.perf_counter() - start) * 1000
    if not result.ok:
        raise RuntimeError(f"{scenario} {policy}: incomplete execution")
    if live:
        if {k: int(v) for k, v in result.values.items()} != EXPECTED:
            raise RuntimeError("wrong inventory result")
        if policy != "v03":
            usage = [v["tokens"] for v in result.trace["team"]["usage"].values()]
        if len(usage) != 4:
            raise RuntimeError("unexpected request count")
    elif result.values["join"] != len(jobs) - 1:
        raise RuntimeError("incomplete handoff")
    attempts = [a for row in result.trace["tools"] for a in row["attempts"]]
    times = sorted(a["end"] - a["start"] for a in attempts)
    peak = max(sum(a["start"] <= b["start"] < a["end"] for a in attempts) for b in attempts)
    return result.trace, dict(
        elapsed_ms=round(wall, 3),
        p95_ms=round(times[math.ceil(0.95 * len(times)) - 1], 3),
        peak=peak,
        tasks=len(jobs),
        requests=len(usage),
        tokens=sum(usage),
    )


async def compare(out, client=None):
    old = baseline()
    live = client is not None
    out.mkdir(exist_ok=True, parents=True)
    path = out / "runs.csv"
    if path.exists():
        raise ValueError("choose a fresh output directory")
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "scenario",
                "repeat",
                "slot",
                "policy",
                "elapsed_ms",
                "p95_ms",
                "peak",
                "tasks",
                "requests",
                "tokens",
            ],
            lineterminator="\n",
        )
        writer.writeheader()
        for scene in ("flash",) if live else SCENARIOS:
            prior = []
            for i, n in enumerate((3,) if live else (2, 3, 6)):
                trace, row = await trial(old, scene, "fixed", 4400 + i, [], client, n)
                prior.append(trace)
                writer.writerow(
                    dict(scenario=scene, repeat=0, slot=i + 1, policy="train", **row)
                )
                stream.flush()
            for i in range(3 if live else 5):
                order = ["v03", "warm"] if live else list(POLICIES)
                if live and i % 2:
                    order.reverse()
                if not live:
                    random.Random(1123 + i).shuffle(order)
                for slot, policy in enumerate(order, 1):
                    trace, row = await trial(old, scene, policy, 8100 + i, prior, client)
                    writer.writerow(
                        dict(scenario=scene, repeat=i + 1, slot=slot, policy=policy, **row)
                    )
                    stream.flush()
                    if policy == "warm" and i == 0:
                        (out / f"{scene}.json").write_text(
                            json.dumps(trace, indent=2), encoding="utf-8"
                        )
                print(scene, i + 1, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--live-key-file",
        type=Path,
        help="Paid: 7 four-agent DeepSeek runs instead of local trials",
    )
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    if not args.summary:
        client = (
            ChatClient.deepseek(key_file=args.live_key_file, max_tokens=64)
            if args.live_key_file
            else None
        )
        asyncio.run(compare(args.out, client))
    with (args.out / "runs.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for scene in dict.fromkeys(r["scenario"] for r in rows):
        for strategy in (*POLICIES, "train"):
            group = [r for r in rows if r["scenario"] == scene and r["policy"] == strategy]
            if group:
                print(
                    scene,
                    strategy,
                    len(group),
                    {
                        k: round(statistics.median(float(x[k]) for x in group), 2)
                        for k in ("elapsed_ms", "p95_ms", "peak")
                    },
                )
    print("tokens", sum(int(r["tokens"]) for r in rows))


if __name__ == "__main__":
    main()
