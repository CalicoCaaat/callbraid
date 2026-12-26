import asyncio
import json
import unittest

from callbraid import dispatch


def call(i, args, name="lookup"):
    return {
        "id": str(i),
        "type": "function",
        "function": {"name": name, "arguments": args},
    }


class BatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_preserves_call_order(self):
        async def lookup(key):
            if key == 1:
                await asyncio.sleep(0.01)
            return {"result": key}

        batch = await dispatch(
            [call("private-a", '{"key":1}'), call("private-b", '{"key":2}')],
            {"lookup": lookup},
            limits={"lookup": 2},
        )
        self.assertEqual(
            [m["tool_call_id"] for m in batch.messages], ["private-a", "private-b"]
        )
        self.assertEqual(json.loads(batch.messages[0]["content"]), {"result": 1})
        self.assertNotIn("private-", json.dumps(batch.run.trace))

    async def test_preflight(self):
        seen = []

        async def lookup(key):
            seen.append(key)

        valid = call(1, '{"key":1}')
        for bad in [
            valid,
            call(2, "{}"),
            call(2, "[]"),
            call(2, "{}", "missing"),
            call(2, '{"key":1,"key":2}'),
            call(2, '{"key": NaN}'),
            call(2, '{"key":1e999}'),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                await dispatch([valid, bad], {"lookup": lookup})
        self.assertFalse(seen)

    async def test_handler_failure(self):
        async def lookup():
            raise RuntimeError("private message")

        batch = await dispatch([call(1, "{}")], {"lookup": lookup})
        self.assertFalse(batch.run.ok)
        self.assertEqual(json.loads(batch.messages[0]["content"]), {"error": "RuntimeError"})
