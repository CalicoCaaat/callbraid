import asyncio
import csv
import json
import unittest
from pathlib import Path

from callbraid import (
    Objective,
    OnlineScheduler,
    Predictive,
    Profile,
    Session,
    Specialist,
    Task,
    analyze,
    render,
)
from callbraid.optimize import measure

ROOT = Path(__file__).resolve().parents[1]


def usage(tokens):
    return Session(
        "private-answer", {"turns": [dict(prompt_tokens=tokens, completion_tokens=0)]}, "stop"
    )


class LearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []

        async def expensive(name, parents):
            self.calls.append("a")
            return usage(100)

        async def cheap(name, parents):
            self.calls.append("b")
            return usage(10)

        self.jobs = [Task("x", "a")]
        self.roles = [Specialist("a", expensive, "api"), Specialist("b", cheap, "api")]
        self.menu = [Profile("base"), Profile("cheap", routes={"a": "b"})]
        self.options = dict(capacities={"api": 2}, scope="demo")
        self.cost = Objective(0, 0, 1, 0, cost_target=10, per_request=2)
        self.model = OnlineScheduler(
            self.menu, objective=self.cost, metered=("a", "b"), discount=0.8, exploration=0
        )

    async def execute(self, model=None, **changes):
        return await (model or self.model).run(
            self.jobs, self.roles, **{**self.options, **changes}
        )

    async def test_discounted_ucb_and_one_execution(self):
        r1, r2, r3 = [await self.execute() for _ in range(3)]
        self.assertEqual(self.calls, ["a", "b", "b"])
        reports = [analyze(r.trace)["team"]["learning"] for r in (r1, r2, r3)]
        self.assertEqual([r["reason"] for r in reports], ["cold", "explore", "exploit"])
        self.assertAlmostEqual(reports[1]["reward"], 1 / 2.2)
        self.assertEqual(reports[0]["cost"], 102)
        arms = next(iter(self.model.snapshot()["contexts"].values()))["arms"]
        self.assertAlmostEqual(arms[0][0], 0.64)
        self.assertAlmostEqual(arms[1][0], 1.8)
        self.assertNotIn("private-answer", render(r2.trace) + json.dumps(self.model.snapshot()))
        r2.trace["team"]["learning"]["reward"] = 0.99
        with self.assertRaises(ValueError):
            analyze(r2.trace)

    def test_confidence_bonus_revisits_old_options(self):
        model = OnlineScheduler(self.menu, exploration=0.2)
        self.assertEqual(model._select([[5.0, 3.0], [0.1, 0.03]]), (1, "explore"))

    async def test_resume_and_context_isolation(self):
        await self.execute()
        saved = json.loads(json.dumps(self.model.snapshot()))
        self.model.restore(saved)
        saved["contexts"].clear()
        r = await self.execute()
        self.assertEqual(r.trace["team"]["learning"]["round"], 2)
        for changes in [dict(scope="other"), dict(workers=1), dict(capacities={"api": 1})]:
            r = await self.execute(**changes)
            self.assertEqual(r.trace["team"]["learning"]["reason"], "cold")
        with self.assertRaises(ValueError):
            self.model.restore({"version": 1, "contexts": {"x" * 64: {"arms": []}}})
        self.assertEqual(len(self.model.snapshot()["contexts"]), 4)

    async def test_failed_validation_does_not_reward_a_fast_wrong_answer(self):
        r = await self.execute(verify=lambda _: False)
        self.assertFalse(r.ok)
        item = analyze(r.trace)["team"]["learning"]
        self.assertEqual((item["status"], item["reward"]), ("invalid", -1))
        await self.execute()
        self.assertEqual(self.calls, ["a", "b"])

    async def test_missing_or_incomplete_usage(self):
        for value in (usage(None), "missing"):

            async def handler(name, parents, value=value):
                return value

            r = await OnlineScheduler([Profile("only")], metered=("a",)).run(
                self.jobs, [Specialist("a", handler, "api")], **self.options
            )
            item = analyze(r.trace)["team"]["learning"]
            self.assertIsNone(item["cost"])
            self.assertEqual((item["status"], item["reward"]), ("unmetered", -1))

        async def fails(name, parents):
            raise RuntimeError("private-message")

        r = await OnlineScheduler([Profile("only")], metered=("a",)).run(
            self.jobs, [Specialist("a", fails, "api")], **self.options
        )
        self.assertEqual(r.trace["team"]["learning"]["status"], "failed")
        self.assertNotIn("private-message", render(r.trace))

    async def test_retry_and_original_worker_denominator(self):
        count = 0

        async def retry(name, parents):
            nonlocal count
            count += 1
            if count == 1:
                raise ConnectionError()
            return usage(3)

        r = await OnlineScheduler([Profile("only")], metered=("a",)).run(
            [Task("x", "a", retries=1, backoff=0)],
            [Specialist("a", retry, "api")],
            **self.options,
        )
        self.assertEqual(r.trace["team"]["learning"]["status"], "unmetered")
        r.trace["tools"][0]["attempts"] = [dict(start=0, end=3), dict(start=3, end=10)]
        report = measure(r, self.cost, 10, 4)
        self.assertEqual(report["utilization"], 0.25)
        self.assertEqual(report["p95_ms"], 7)

    async def test_no_side_effects_for_bad_profiles(self):
        for p in [
            Profile("large", workers=5),
            Profile("large", limits={"api": 3}),
            Profile("typo", routes={"a": "unknown"}),
            Profile("other", limits={"unknown": 2}),
        ]:
            with self.assertRaises(ValueError):
                await self.execute(OnlineScheduler([Profile("base"), p]))
        self.assertEqual(self.calls, [])
        for invalid in [[], [Profile("x", workers=2)], [Profile("x"), Profile("x")]]:
            with self.assertRaises(ValueError):
                OnlineScheduler(invalid)
        for args in [
            dict(wall=-0.1),
            dict(wall_ms=0),
            dict(cost=float("inf")),
            dict(per_token=0),
        ]:
            with self.assertRaises(ValueError):
                Objective(**args)

    async def test_cross_pool_and_capped_graph(self):
        async def local(name, parents):
            return 42

        self.roles.append(Specialist("local", local, "cpu"))
        learner = OnlineScheduler(
            [Profile("base"), Profile("edge", workers=1, routes={"a": "local"})]
        )
        for _ in range(2):
            result = await self.execute(
                learner,
                policy=Predictive(targets_ms={"api": 100}),
                capacities={"cpu": 1, "api": 2},
            )
        self.assertEqual(result.values["x"], 42)
        self.assertEqual(result.trace["workers"], 1)
        self.assertEqual(result.trace["team"]["learning"]["workers"], 4)

    async def test_cancellation_and_overlapping_streams(self):
        started = asyncio.Event()

        async def blocked(name, parents):
            started.set()
            await asyncio.Event().wait()

        self.roles[0] = Specialist("a", blocked, "api")
        pending = asyncio.create_task(self.execute())
        await asyncio.wait_for(started.wait(), 2)
        with self.assertRaises(RuntimeError):
            await self.execute()
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(self.model.snapshot()["contexts"], {})
        self.model.restore(self.model.snapshot())


class EvidenceTests(unittest.TestCase):
    def test_all_rounds_and_usage(self):
        for kind, scenes, streams, steps, profiles in [
            (
                "local",
                ["speed", "budget", "limited", "shift"],
                3,
                16,
                ["default", "paced", "economy", "online"],
            ),
            ("live", ["flash"], 1, 6, ["default", "brief", "online"]),
        ]:
            with (ROOT / f"benchmarks/results/online-{kind}/runs.csv").open(
                encoding="utf-8"
            ) as f:
                rows = list(csv.DictReader(f))
            expected = [
                (s, i, j, p)
                for s in scenes
                for i in range(1, streams + 1)
                for j in range(1, steps + 1)
                for p in profiles
            ]
            self.assertCountEqual(
                [(r["scenario"], int(r["stream"]), int(r["step"]), r["policy"]) for r in rows],
                expected,
            )
            for r in rows:
                self.assertEqual(r["status"], "ok")
                self.assertTrue(0 <= float(r["reward"]) <= 1)
                self.assertTrue(0 <= float(r["utilization"]) <= 1)
                self.assertIn(r["profile"], profiles[:-1])
                if r["step"] == "1" and r["policy"] == "online":
                    self.assertEqual(r["reason"], "cold")
                if kind == "live":
                    self.assertEqual(int(r["requests"]), 4)
            sample = "live" if kind == "live" else "budget"
            trace = json.loads(
                (ROOT / f"examples/learn-{sample}.json").read_text(encoding="utf-8")
            )
            item = analyze(trace)["team"]["learning"]
            row = next(
                r
                for r in rows
                if r["stream"] == "1"
                and r["step"] == str(steps)
                and r["scenario"] == trace["team"]["scope"]
                and r["policy"] == "online"
            )
            self.assertAlmostEqual(item["reward"], float(row["reward"]))
