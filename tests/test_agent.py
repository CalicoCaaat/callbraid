import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from callbraid import Adaptive, ChatError, agent, analyze, render

SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "read",
            "parameters": {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
        },
    }
]


def call(key, value="hidden-input"):
    return {
        "id": key,
        "type": "function",
        "function": {"name": "read", "arguments": json.dumps({"value": value})},
    }


def reply(*calls):
    return {
        "choices": [
            {
                "finish_reason": "tool_calls" if calls else "stop",
                "message": {
                    "role": "assistant",
                    "content": None if calls else "hidden-answer",
                    "tool_calls": list(calls),
                },
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 15},
    }


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.invocations = []

    async def handler(self, value):
        self.invocations.append(value)
        if value == "fail":
            raise RuntimeError("hidden-error")
        if value == "wait":
            await asyncio.Event().wait()
        return {"response": "hidden-output"}

    def execute(self, model, **kwargs):
        return agent(
            "hidden-prompt",
            model=model,
            tools=SCHEMA,
            handlers={"read": self.handler},
            **kwargs,
        )

    async def test_feedback_state_survives_model_turns(self):
        model = AsyncMock(side_effect=[reply(call("a")), reply(call("b"), call("c")), reply()])
        result = await self.execute(model, workers=4, adaptive=Adaptive(1))
        stats = analyze(result.trace)
        events = stats["adaptive"]["events"]
        self.assertEqual([e["limit"] for e in events], [1, 2, 3])
        self.assertLess(events[1]["at"], result.trace["tools"][2]["attempts"][0]["start"])
        self.assertGreaterEqual(events[2]["at"], result.trace["tools"][2]["attempts"][0]["end"])
        self.assertEqual(stats["model"]["requests"], 3)

    async def test_two_rounds_reused_id_and_private_data(self):
        model = AsyncMock(
            side_effect=[
                reply(call("hidden-id"), call("b", {"turns": "hidden-arg"})),
                reply(call("hidden-id")),
                reply(),
            ]
        )
        result = await self.execute(model, workers=2, limits={"read": 1})
        self.assertTrue(result.ok)
        self.assertEqual(result.answer, "hidden-answer")
        self.assertNotIn("hidden-", repr(result))
        self.assertNotIn("hidden-", render(result.trace))
        history = model.await_args_list[-1].args[0]
        self.assertEqual(
            [m["role"] for m in history],
            ["user", "assistant", "tool", "tool", "assistant", "tool"],
        )
        self.assertEqual(
            [m["tool_call_id"] for m in history if m["role"] == "tool"],
            ["hidden-id", "b", "hidden-id"],
        )
        rows = result.trace["tools"]
        self.assertEqual(len({r["name"] for r in rows}), 6)
        self.assertEqual(rows[3]["needs"], [rows[1]["name"], rows[2]["name"]])
        self.assertEqual(rows[4]["needs"], [rows[3]["name"]])
        stats = analyze(result.trace)
        self.assertEqual(stats["model"]["requests"], 3)
        self.assertEqual(stats["model"]["calls"], 3)
        self.assertEqual(stats["model"]["prompt_tokens"], 300)
        self.assertEqual(stats["model"]["completion_tokens"], 45)
        self.assertGreaterEqual(stats["measured"]["ms"], stats["model"]["ms"])

    async def test_final_answer_without_calls_or_usage(self):
        response = reply()
        del response["usage"]
        result = await self.execute(AsyncMock(return_value=response))
        self.assertTrue(result.ok)
        stats = analyze(result.trace)
        self.assertIsNone(stats["model"]["prompt_tokens"])
        self.assertEqual(stats["model"]["calls"], 0)
        render(result.trace)

    async def test_batch_failure_stops_after_siblings(self):
        model = AsyncMock(return_value=reply(call("a"), call("b", "fail"), call("c")))
        result = await self.execute(model)
        self.assertEqual(result.stop_reason, "tool_error")
        self.assertEqual(
            [r["status"] for r in result.trace["tools"]], ["ok", "ok", "error", "ok"]
        )
        self.assertNotIn("hidden-", render(result.trace))
        self.assertEqual(model.await_count, 1)

    async def test_tool_timeout(self):
        result = await self.execute(
            AsyncMock(return_value=reply(call("a", "wait"))), tool_timeout=0.01
        )
        self.assertEqual(result.stop_reason, "tool_error")
        self.assertIn("TimeoutError", render(result.trace))

    async def test_request_limit_before_last_batch(self):
        model = AsyncMock(return_value=reply(call("a")))
        session = await self.execute(model, max_requests=1)
        self.assertEqual(session.stop_reason, "request_limit")
        self.assertFalse(session.ok)
        self.assertEqual(self.invocations, [])
        self.assertEqual(analyze(session.trace)["model"]["requests"], 1)

    async def test_call_budget_is_global(self):
        model = AsyncMock(side_effect=[reply(call("a")), reply(call("b"), call("c"))])
        with self.assertRaisesRegex(ChatError, "budget"):
            await self.execute(model, max_calls=2)
        self.assertEqual(len(self.invocations), 1)

    async def test_registration_and_budget_checked_before_network(self):
        model = AsyncMock()
        for options in [
            {"workers": 0},
            {"limits": {"no": 1}},
            {"max_calls": 0},
            {"max_requests": -1},
        ]:
            with self.assertRaises(ValueError):
                await self.execute(model, **options)
        with self.assertRaises(ValueError):
            await agent("test", model=model, tools=SCHEMA, handlers={})
        model.assert_not_awaited()

    async def test_bad_call_cannot_partially_execute(self):
        bad = call("b")
        bad["function"]["name"] = "missing"
        for item in [bad, call("a"), {}, {"id": "hidden"}]:
            with self.assertRaises((ValueError, ChatError)):
                await self.execute(AsyncMock(return_value=reply(call("a"), item)))
        self.assertEqual(self.invocations, [])

    async def test_truncated_or_malformed_completion(self):
        truncated = reply(call("a"))
        truncated["choices"][0]["finish_reason"] = "length"
        for response in [truncated, {"choices": []}, None, {"choices": [{}]}]:
            with self.assertRaises(ChatError):
                await self.execute(AsyncMock(return_value=response))
        self.assertEqual(self.invocations, [])

    async def test_metadata_projection_and_validation(self):
        trace = (await self.execute(AsyncMock(return_value=reply()))).trace
        trace["turns"][0]["text"] = "hidden-text"
        self.assertNotIn("hidden-text", render(trace))
        for value in [-1, "NaN", True]:
            trace["turns"][0]["prompt_tokens"] = value
            with self.assertRaises(ValueError):
                analyze(trace)
