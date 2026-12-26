import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from callbraid import Adaptive, Overloaded, Tool, analyze, dispatch, render, run
from callbraid.adaptive import _Controller


class PolicyTests(unittest.TestCase):
    def test_bounds_and_targets(self):
        for spec in [
            dict(start=True),
            dict(start=0),
            dict(start=1.1),
            dict(target_ms=0),
            dict(target_ms=float("nan")),
            dict(target_ms=True),
        ]:
            with self.assertRaises(ValueError):
                Adaptive(**spec)

    def test_overload_dominates_and_stale_calls_cannot_cut_twice(self):
        ctrl = _Controller(Adaptive(start=6), 8)
        full = (0, 6, True)
        ctrl.observe(1, [(full, 1, "ok")] * 6 + [(full, 1, "overload")])
        self.assertEqual(ctrl.limit, 3)
        ctrl.observe(2, [(full, 1, "overload")] * 3)
        self.assertEqual(ctrl.limit, 3)
        ctrl.observe(3, [((1, 3, True), 1, "overload")])
        self.assertEqual(ctrl.limit, 1)
        self.assertEqual([x["limit"] for x in ctrl.events], [6, 3, 1])

    def test_unsaturated_work_cannot_inflate_limit(self):
        ctrl = _Controller(Adaptive(), 4)
        ctrl.observe(1, [((0, 2, False), 4, "ok")] * 12)
        self.assertEqual(ctrl.limit, 2)
        ctrl.observe(2, [((0, 2, True), 4, "ok")] * 2)
        self.assertEqual(ctrl.limit, 3)
        ctrl.observe(3, [((0, 2, True), 4, "ok")] * 8)
        self.assertEqual(ctrl.limit, 3)

    def test_latency_requires_consecutive_samples_and_recovery_holds(self):
        ctrl = _Controller(Adaptive(target_ms=10), 3)
        for i, d in enumerate([22, 10, 11], 1):
            ctrl.observe(i, [((0, 2, True), d, "ok")])
        self.assertEqual(ctrl.limit, 2)
        ctrl.observe(4, [((0, 2, True), 20, "ok")])
        self.assertEqual(ctrl.limit, 1)
        self.assertEqual(ctrl.events[-1]["reason"], "latency")
        ctrl.observe(5, [((1, 1, True), 4, "ok")] * 3)
        self.assertEqual(ctrl.limit, 1)
        ctrl.observe(6, [((1, 1, True), 4, "ok")])
        self.assertEqual(ctrl.limit, 2)

    def test_ceiling_and_floor(self):
        ctrl = _Controller(Adaptive(start=8), 1)
        ctrl.observe(1, [((0, 1, True), 1, "overload")])
        ctrl.observe(2, [((1, 1, True), 1, "ok")] * 20)
        self.assertEqual(ctrl.limit, 1)
        self.assertEqual(len(ctrl.events), 1)


class AdaptiveRunTests(unittest.IsolatedAsyncioTestCase):
    async def test_pool_and_global_limits_during_growth(self):
        active = peak = pool = pool_peak = 0

        def handler(limited):
            async def work(_):
                nonlocal active, peak, pool, pool_peak
                active += 1
                pool += int(limited)
                peak = max(peak, active)
                pool_peak = max(pool_peak, pool)
                await asyncio.sleep(0)
                active -= 1
                pool -= int(limited)

            return work

        tasks = [
            Tool(str(i), handler(i % 2 == 0), pool="p" if i % 2 == 0 else None)
            for i in range(32)
        ]
        result = await run(tasks, workers=4, limits={"p": 1}, adaptive=Adaptive(start=1))
        self.assertTrue(result.ok)
        self.assertEqual(peak, 4)
        self.assertEqual(pool_peak, 1)
        stats = analyze(result.trace)
        self.assertEqual([e["limit"] for e in stats["adaptive"]["events"]], [1, 2, 3, 4])

    async def test_drain_in_flight_work_before_new_admission(self):
        started, release, resumed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        active = 0

        async def fail(_):
            await started.wait()
            raise Overloaded()

        async def hold(_):
            nonlocal active
            active += 1
            if active == 3:
                started.set()
            await release.wait()
            active -= 1

        async def later(_):
            resumed.set()
            return active

        jobs = [
            Tool("fail", fail),
            *[Tool(str(i), hold) for i in range(3)],
            Tool("later", later),
        ]
        async with asyncio.timeout(2):
            task = asyncio.create_task(run(jobs, workers=4, adaptive=Adaptive(4)))
            await started.wait()
            for _ in range(10):
                await asyncio.sleep(0)
            self.assertFalse(resumed.is_set())
            release.set()
            result = await task
        self.assertEqual(result.values["later"], 0)
        self.assertEqual(result.trace["adaptive"]["events"][1]["limit"], 2)
        self.assertEqual(len(result.values), 4)
        render(result.trace)

    async def test_retry_signal_and_unrelated_error(self):
        flaky = AsyncMock(side_effect=[Overloaded(), 42])
        other = AsyncMock(side_effect=ValueError())
        result = await run(
            [Tool("x", flaky, retries=1, backoff=0), Tool("y", other)],
            adaptive=Adaptive(4),
            workers=4,
        )
        self.assertEqual(result.values, {"x": 42})
        self.assertEqual(
            [e["reason"] for e in result.trace["adaptive"]["events"]], ["start", "overload"]
        )
        analyze(result.trace)

    async def test_timeout_without_implicit_retry(self):
        async def slow(_):
            await asyncio.Event().wait()

        result = await run([Tool("slow", slow, timeout=0.01)], adaptive=Adaptive(2))
        self.assertEqual(result.trace["adaptive"]["events"][-1]["limit"], 1)
        self.assertEqual(len(result.trace["tools"][0]["attempts"]), 1)

    async def test_batch_and_isolated_sessions(self):
        policy = Adaptive(1)

        async def work():
            return 1

        calls = [
            dict(id=str(i), type="function", function={"name": "f", "arguments": "{}"})
            for i in range(6)
        ]
        group = await asyncio.gather(
            *(dispatch(calls, {"f": work}, adaptive=policy) for _ in range(2))
        )
        for batch in group:
            stats = analyze(batch.run.trace)
            self.assertEqual([e["limit"] for e in stats["adaptive"]["events"]], [1, 2, 3, 4])
            self.assertEqual(len(batch.messages), 6)

    async def test_fixed_trace_and_replay_compatibility(self):
        fixed = await run([Tool("ok", AsyncMock(return_value=3))])
        self.assertNotIn("adaptive", fixed.trace)
        result = await run([Tool("ok", AsyncMock(return_value=3))], adaptive=Adaptive())
        old = json.loads(json.dumps(result.trace))
        del old["adaptive"]
        self.assertEqual(analyze(old)["replay"], analyze(result.trace)["replay"])

    async def test_invalid_history_and_projection(self):
        result = await run([Tool("ok", AsyncMock(return_value=3))], adaptive=Adaptive())
        event = result.trace["adaptive"]["events"][0]
        event["private"] = "do-not-distribute"
        self.assertNotIn("do-not-distribute", render(result.trace))
        for change in [{"limit": 99}, {"reason": "unknown"}, {"at": 1e6}]:
            bad = json.loads(json.dumps(result.trace))
            bad["adaptive"]["events"][0].update(change)
            with self.assertRaises(ValueError):
                analyze(bad)

    async def test_cancel_cleans_up(self):
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def hold(_):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        task = asyncio.create_task(run([Tool("x", hold)], adaptive=Adaptive()))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(stopped.is_set())
