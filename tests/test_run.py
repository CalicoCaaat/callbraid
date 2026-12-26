import asyncio
import json
import unittest

from callbraid import Tool, analyze, run


async def echo(inputs):
    return dict(inputs)


class RunTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_before_side_effects(self):
        seen = []

        async def side_effect(_):
            seen.append(True)

        for tools, options in [
            ([], {}),
            ([Tool("x", echo), Tool("x", echo)], {}),
            ([Tool("x", echo, ("z",))], {}),
            ([Tool("x", echo, ("y",)), Tool("y", echo, ("x",))], {}),
            ([Tool("x", echo, pool="git")], {}),
            ([Tool("x", echo, timeout=0)], {}),
            ([Tool("x", echo, backoff=float("nan"))], {}),
            ([Tool("x", echo, retries=-1)], {}),
            ([Tool("x", echo, retry_on=(BaseException,))], {}),
            ([Tool("x", echo)], {"workers": False}),
            ([Tool("x", echo)], {"limits": {"p": 0}}),
        ]:
            with (
                self.subTest(options=options, tools=tools),
                self.assertRaises(ValueError),
            ):
                await run([Tool("side", side_effect), *tools] if tools else [], **options)
        self.assertEqual(seen, [])

    async def test_out_of_order_join(self):
        result = await run([Tool("b", echo, ("a",)), Tool("a", echo), Tool("c", echo)])
        self.assertEqual(result.values["b"], {"a": {}})
        self.assertTrue(result.ok)
        analyze(result.trace)

    async def test_pool_bypass_and_concurrency(self):
        gate = asyncio.Event()
        order = []

        async def first(_):
            order.append(1)
            await gate.wait()
            order.append(3)

        async def second(_):
            order.append(4)

        async def independent(_):
            order.append(2)
            gate.set()

        async with asyncio.timeout(2):
            await run(
                [
                    Tool("a", first, pool="p"),
                    Tool("b", second, pool="p"),
                    Tool("c", independent),
                ],
                workers=2,
                limits={"p": 1},
            )
        self.assertEqual(order, [1, 2, 3, 4])

    async def test_worker_cap(self):
        active = high = 0

        async def call(_):
            nonlocal active, high
            active += 1
            high = max(active, high)
            await asyncio.sleep(0)
            active -= 1

        await run([Tool(str(i), call) for i in range(20)], workers=3)
        self.assertEqual(high, 3)

    async def test_retry_frees_pool(self):
        calls = []

        async def flaky(_):
            calls.append("a")
            if len(calls) == 1:
                raise ConnectionError("sensitive text")
            return "private result"

        async def other(_):
            calls.append("b")

        result = await run(
            [
                Tool("a", flaky, pool="p", retries=1, backoff=0.05),
                Tool("b", other, pool="p"),
            ],
            workers=1,
            limits={"p": 1},
        )
        self.assertTrue(result.ok)
        self.assertEqual(calls, ["a", "b", "a"])
        self.assertNotIn("private result", json.dumps(result.trace))
        self.assertNotIn("sensitive text", json.dumps(result.trace))
        analyze(result.trace)

    async def test_retry_wakes_with_unfinished_task(self):
        done = asyncio.Event()
        count = 0

        async def flaky(_):
            nonlocal count
            count += 1
            if count == 1:
                raise TimeoutError()
            done.set()

        async def long(_):
            await done.wait()

        async with asyncio.timeout(2):
            result = await run([Tool("a", flaky, retries=1, backoff=0.01), Tool("b", long)])
        self.assertTrue(result.ok)

    async def test_terminal_error_propagates_only_downstream(self):
        async def bad(_):
            raise ValueError("not transient")

        result = await run(
            [
                Tool("c", echo, ("b",)),
                Tool("b", echo, ("a",)),
                Tool("a", bad, retries=3),
                Tool("d", echo),
            ]
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.values, {"d": {}})
        self.assertEqual(
            [r["status"] for r in result.trace["tools"]],
            ["skipped", "skipped", "error", "ok"],
        )
        self.assertEqual(len(result.trace["tools"][2]["attempts"]), 1)
        analyze(result.trace)

    async def test_timeout_retries(self):
        async def stalled(_):
            await asyncio.Event().wait()

        result = await run([Tool("a", stalled, timeout=0.01, retries=1, backoff=0)])
        self.assertEqual(
            [a["error"] for a in result.trace["tools"][0]["attempts"]],
            ["TimeoutError", "TimeoutError"],
        )
        analyze(result.trace)

    async def test_cancel_drains_children(self):
        entered, exited = asyncio.Event(), asyncio.Event()

        async def blocked(_):
            try:
                entered.set()
                await asyncio.Event().wait()
            finally:
                exited.set()

        task = asyncio.create_task(run([Tool("x", blocked)]))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(exited.is_set())
