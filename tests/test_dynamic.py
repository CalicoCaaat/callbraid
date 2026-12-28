import asyncio
import csv
import json
import secrets
import unittest
from dataclasses import replace
from pathlib import Path

from callbraid import (
    Confidence,
    Node,
    Predictive,
    Specialist,
    Task,
    Unavailable,
    analyze,
    render,
    run_team,
    serve,
)
from callbraid.adaptive import Adaptive, _Controller
from callbraid.trust import Guard

ROOT = Path(__file__).resolve().parents[1]


class TrustTests(unittest.IsolatedAsyncioTestCase):
    async def execute(self, history=(), config=None):
        async def work(name, inputs):
            return 1

        return (
            await run_team(
                [Task(str(i), "a") for i in range(6)],
                [Specialist("a", work, "api")],
                capacities={"api": 6},
                scope="test",
                workers=6,
                policy=Predictive(history=history, confidence=config) if history else None,
            )
        ).trace

    async def test_age_gate_and_missing_clock(self):
        history = [await self.execute(), await self.execute()]
        for config, level in [
            (None, 6),
            (Confidence(ages=(0, 0)), 6),
            (Confidence(ages=(14400, 18000)), 2),
        ]:
            t = await self.execute(history, config)
            self.assertEqual(t["team"]["windows"]["api"]["events"][0]["limit"], level)
            analyze(t)
        for trace in history:
            del trace["team"]["recorded_at"]
        t = await self.execute(history, Confidence())
        self.assertEqual(t["team"]["confidence"]["api"]["score"], 0)
        self.assertEqual(t["team"]["estimates_ms"], {})
        with self.assertRaises(ValueError):
            await self.execute(history, Confidence(ages=(0,)))

    async def test_one_run_is_not_independent_evidence(self):
        prior = await self.execute()
        t = await self.execute([prior], Confidence(ages=(0,)))
        self.assertEqual(t["team"]["confidence"]["api"]["events"][0]["mode"], "cautious")
        self.assertEqual(t["team"]["windows"]["api"]["events"][0]["limit"], 2)
        copied = await self.execute(
            [prior, json.loads(json.dumps(prior))], Confidence(ages=(0, 0))
        )
        self.assertEqual(copied["team"]["sources"], 1)
        self.assertEqual(copied["team"]["confidence"]["api"]["events"][0]["mode"], "cautious")

    def test_inflight_alarm_and_epoch_recovery(self):
        config = Confidence(recovery=3)
        g = Guard(config, {6: [(True, 1, i) for i in range(4)]}, 2)
        ctrl = _Controller(Adaptive(g.start, 50), 6)
        g.watch("slow", ctrl, 1)
        self.assertEqual(g.poll(ctrl, 42), 51)
        g.poll(ctrl, 51)
        self.assertEqual((g.mode, ctrl.limit), ("fallback", 2))
        g.observe(ctrl, 55, [((0, 6, True), 2, "ok", "a")] * 5, {})
        self.assertEqual(g.streak, 0)
        for i in range(3):
            g.observe(ctrl, 60 + i, [((1, 2, True), 2, "ok", "a")], {})
        self.assertEqual(g.mode, "recovered")
        self.assertEqual([e["mode"] for e in g.events], ["trusted", "fallback", "recovered"])

    def test_validation(self):
        for opts in [
            dict(half_life=0),
            dict(ages=(-1,)),
            dict(recovery=True),
            dict(threshold=1.1),
        ]:
            with self.assertRaises(ValueError):
                Confidence(**opts)
        trace = json.loads((ROOT / "examples/dynamic-recovery.json").read_text())
        analyze(trace)
        trace["team"]["confidence"]["api"]["events"][1]["mode"] = "trusted"
        with self.assertRaises(ValueError):
            analyze(trace)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, name, role, slots=1):
        node = Node(
            name,
            0,
            slots,
            {"cpu": slots, "ram": 2 * slots},
            (role.name,),
            secrets.token_hex(32),
        )
        server = await serve(node, [role])
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        return replace(node, port=server.sockets[0].getsockname()[1])

    async def test_handoff_placement_and_validation(self):
        async def read(name, inputs):
            await asyncio.sleep(0.005)
            return 7

        async def combine(name, inputs):
            return sum(inputs.values())

        a = Specialist("lookup", read, "cpu", {"ram": 2})
        b = Specialist("merge", combine, "cpu", {"ram": 1})
        nodes = [
            await self.start("one", a),
            await self.start("two", a),
            await self.start("three", b),
        ]
        jobs = [Task("a", "lookup"), Task("b", "lookup"), Task("c", "merge", ("a", "b"))]
        r = await run_team(
            jobs, [a, b], nodes=nodes, capacities={"cpu": 3, "ram": 4}, scope="case"
        )
        self.assertEqual(r.values["c"], 14)
        self.assertEqual(
            [row["attempts"][0]["node"] for row in r.trace["tools"]], ["one", "two", "three"]
        )
        self.assertNotIn(nodes[0].token, json.dumps(r.trace) + render(r.trace) + repr(nodes))
        r.trace["team"]["nodes"]["one"]["capacities"]["ram"] = 1
        with self.assertRaises(ValueError):
            analyze(r.trace)
        with self.assertRaisesRegex(ValueError, "no node"):
            await run_team(
                jobs, [a, b], nodes=nodes[:2], capacities={"cpu": 3, "ram": 4}, scope="case"
            )

    async def test_worker_rechecks_capacity(self):
        ready = asyncio.Event()
        finish = asyncio.Event()

        async def work(name, inputs):
            ready.set()
            await finish.wait()
            return 42

        node = await self.start("one", Specialist("role", work, "cpu"))
        pending = asyncio.create_task(node.call("role", "first", {}))
        try:
            await asyncio.wait_for(ready.wait(), 3)
            with self.assertRaises(Unavailable):
                await node.call("role", "second", {})
        finally:
            finish.set()
            self.assertEqual(await pending, 42)

    async def test_refused_then_failover(self):
        calls = []

        async def work(name, inputs):
            calls.append(name)
            return 1

        role = Specialist("task", work, "cpu")
        node = await self.start("up", role)
        closed = await asyncio.start_server(None, "127.0.0.1", 0)
        bad = replace(node, name="down", port=closed.sockets[0].getsockname()[1])
        closed.close()
        await closed.wait_closed()
        r = await run_team(
            [Task("a", "task", retries=1, backoff=0)],
            [role],
            nodes=[bad, node],
            capacities={"cpu": 2},
            scope="case",
        )
        self.assertTrue(r.ok)
        self.assertEqual(calls, ["a"])
        self.assertEqual(
            [a["error"] for a in r.trace["tools"][0]["attempts"]], ["Unavailable", None]
        )
        analyze(r.trace)

    async def test_lost_reply_never_retried(self):
        calls = []

        async def drop(reader, writer):
            await reader.readline()
            calls.append(1)
            writer.close()

        async def local(name, inputs):
            calls.append(2)

        role = Specialist("task", local, "cpu")
        good = await self.start("good", role)
        async with await asyncio.start_server(drop, "127.0.0.1", 0) as server:
            bad = replace(good, name="lost", port=server.sockets[0].getsockname()[1])
            r = await run_team(
                [Task("a", "task", retries=2), Task("b", "task", ("a",))],
                [role],
                nodes=[bad, good],
                capacities={"cpu": 2},
                scope="case",
            )
        self.assertEqual(calls, [1])
        self.assertEqual(r.trace["tools"][0]["attempts"][0]["error"], "OutcomeUnknown")
        self.assertEqual(r.trace["tools"][1]["status"], "skipped")
        analyze(r.trace)

    async def test_invalid_token_cannot_invoke_handler(self):
        calls = []

        async def work(name, parents):
            calls.append(1)

        role = Specialist("task", work, "cpu")
        node = await self.start("good", role)
        r = await run_team(
            [Task("a", "task")],
            [role],
            nodes=[replace(node, token="X" * 32)],
            capacities={"cpu": 1},
            scope="case",
        )
        self.assertFalse(r.ok)
        self.assertFalse(calls)


class ResultsTests(unittest.TestCase):
    def test_recorded_matrix(self):
        for name, scenes, n in [
            ("local", ["stable", "aged", "surprise", "rebound", "skew"], 5),
            ("live", ["flash"], 3),
        ]:
            with (ROOT / f"benchmarks/results/dynamic-{name}/runs.csv").open(
                encoding="utf-8"
            ) as f:
                rows = list(csv.DictReader(f))
            expected = [
                (s, i, p) for s in scenes for i in range(1, n + 1) for p in ("v04", "v05")
            ]
            expected += [(s, 0, "train") for s in scenes for _ in range(2)]
            self.assertCountEqual(
                [(r["scenario"], int(r["repeat"]), r["policy"]) for r in rows], expected
            )
            for r in rows:
                self.assertEqual(int(r["requests"]), 4 if name == "live" else 0)
                if r["scenario"] in ("skew", "flash"):
                    self.assertEqual(int(r["west"]) + int(r["east"]), int(r["tasks"]))
