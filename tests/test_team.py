import asyncio
import json
import unittest

from callbraid import (
    Overloaded,
    Predictive,
    Session,
    Specialist,
    Task,
    Tool,
    analyze,
    render,
    run,
    run_team,
)


class TeamTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_or_nothing_and_bypass(self):
        order = []
        ready = asyncio.Event()

        async def work(name, inputs):
            order.append(name)
            if name == "first":
                await asyncio.wait_for(ready.wait(), 1)
            if name == "light":
                ready.set()

        team = [
            Specialist("A", work, "cpu", {"ram": 2}),
            Specialist("B", work, "net", {"ram": 2}),
            Specialist("C", work, "net", {"ram": 1}),
        ]
        result = await run_team(
            [Task("first", "A"), Task("blocked", "B"), Task("light", "C")],
            team,
            capacities={"ram": 3, "net": 1, "cpu": 1},
            scope="case",
        )
        self.assertTrue(result.ok)
        self.assertEqual(order, ["first", "light", "blocked"])
        analyze(result.trace)
        result.trace["limits"]["ram"] = 2
        with self.assertRaisesRegex(ValueError, "concurrency"):
            analyze(result.trace)

    async def test_backoff_releases_both_budgets(self):
        calls = []

        async def retry(_):
            calls.append("retry")
            if len(calls) == 1:
                raise ConnectionError()

        async def other(_):
            calls.append("other")

        args = dict(pool="api", resources={"ram": 2})
        result = await run(
            [Tool("a", retry, retries=1, backoff=0.02, **args), Tool("b", other, **args)],
            limits={"api": 1, "ram": 2},
        )
        self.assertTrue(result.ok)
        self.assertEqual(calls, ["retry", "other", "retry"])
        analyze(result.trace)

    async def test_preflight(self):
        called = []

        async def work(name, inputs):
            called.append(name)

        for demand in ({"cpu": 1}, {"ram": 3}, {"ram": 0}, {"ram": True}, {"other": 1}):
            with self.assertRaises(ValueError):
                await run_team(
                    [Task("x", "a")],
                    [Specialist("a", work, "cpu", demand)],
                    capacities={"cpu": 1, "ram": 2},
                    scope="case",
                )
        member = Specialist("a", work, "cpu")
        for members in ([], [member, member]):
            with self.assertRaises(ValueError):
                await run_team([Task("x", "a")], members, capacities={"cpu": 1}, scope="case")
        self.assertFalse(called)

    async def test_critical_path_scope_lookback_and_signature(self):
        order = []

        async def work(name, inputs):
            order.append(name)
            await asyncio.sleep(0.001)

        tasks = [Task("solo", "a"), Task("root", "a"), Task("tail", "a", ("root",))]

        async def execute(scope, policy=None, cost=1):
            order.clear()
            result = await run_team(
                tasks,
                [Specialist("a", work, "cpu", {"ram": cost})],
                workers=1,
                capacities={"cpu": 3, "ram": 2},
                scope=scope,
                policy=policy,
            )
            return result.trace

        prior = await execute("one")
        self.assertEqual(order[0], "solo")
        warm = await execute("one", Predictive([prior]))
        self.assertEqual(order[0], "root")
        self.assertEqual(warm["team"]["sources"], 1)
        self.assertGreater(warm["team"]["estimates_ms"]["a"], 0)
        unrelated = await execute("two", Predictive([warm]))
        self.assertEqual(order[0], "solo")
        for trace in (
            unrelated,
            await execute("one", Predictive([prior, unrelated], lookback=1)),
            await execute("one", Predictive([prior]), cost=2),
        ):
            self.assertEqual(trace["team"]["sources"], 0)
            self.assertEqual(trace["team"]["estimates_ms"], {})
        prior["tools"][0]["attempts"][0]["units"] = 7
        with self.assertRaises(ValueError):
            await execute("one", Predictive([prior]))

    async def test_warm_start_clamped_and_separate_feedback(self):
        async def good(name, inputs):
            return 1

        async def overloaded(name, inputs):
            raise Overloaded()

        tasks = [Task(str(i), "a") for i in range(3)] + [
            Task("other", "b"),
            Task("child", "b", ("0",)),
        ]

        async def execute(handler, cap, policy):
            return await run_team(
                tasks,
                [Specialist("a", handler, "net"), Specialist("b", good, "cpu")],
                capacities={"net": cap, "cpu": 2},
                scope="demo",
                policy=policy,
            )

        prior = await execute(good, 3, None)
        warm = await execute(overloaded, 3, Predictive([prior.trace]))
        self.assertFalse(warm.ok)
        self.assertEqual(warm.trace["tools"][-1]["status"], "skipped")
        windows = warm.trace["team"]["windows"]
        self.assertEqual([e["limit"] for e in windows["net"]["events"]], [3, 1])
        self.assertEqual([e["limit"] for e in windows["cpu"]["events"]], [1, 2])
        analyze(warm.trace)
        smaller = await execute(good, 1, Predictive([prior.trace]))
        self.assertTrue(smaller.ok)
        self.assertEqual(smaller.trace["team"]["windows"]["net"]["events"][0]["limit"], 1)

    async def test_handoff_and_privacy(self):
        observed = {}

        async def work(name, inputs):
            observed[name] = dict(inputs)
            if name == "mid":
                return Session(
                    "private-answer",
                    {"turns": [{"prompt_tokens": 12, "completion_tokens": 1}]},
                    "stop",
                )
            return "private-value"

        result = await run_team(
            [Task("start", "a"), Task("mid", "b", ("start",)), Task("end", "a", ("mid",))],
            [Specialist("a", work, "cpu"), Specialist("b", work, "api")],
            capacities={"api": 1, "cpu": 1},
            scope="handoff",
        )
        self.assertEqual(observed["mid"], {"start": "private-value"})
        self.assertEqual(observed["end"], {"mid": "private-answer"})
        self.assertEqual(result.trace["team"]["usage"], {"mid": {"requests": 1, "tokens": 13}})
        self.assertNotIn("private-", json.dumps(result.trace) + render(result.trace))
