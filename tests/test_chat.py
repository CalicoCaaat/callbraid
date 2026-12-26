import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from callbraid import ChatClient, ChatError
from callbraid.live import inventory


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        creds = patch.dict(
            os.environ,
            {"DEEPSEEK_API_KEY": "test-deepseek-value", "OPENAI_API_KEY": "test-openai-value"},
        )
        creds.start()
        self.addCleanup(creds.stop)
        transport = patch("callbraid.chat.http.client.HTTPSConnection")
        self.connect = transport.start()
        self.addCleanup(transport.stop)
        self.conn = self.connect.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"choices":[]}'

    async def test_deepseek(self):
        client = ChatClient.deepseek()
        self.assertNotIn("test-deepseek", repr(client))
        await client([{"role": "user", "content": "test"}], [])
        self.connect.assert_called_once_with("api.deepseek.com", timeout=30)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer test-deepseek-value")
        self.assertNotIn(b"test-deepseek", body)
        self.assertEqual(json.loads(body)["model"], "deepseek-flash")
        self.assertEqual(json.loads(body)["thinking"], {"type": "disabled"})
        self.conn.close.assert_called_once()

    async def test_openai_uses_separate_key_and_parameters(self):
        await ChatClient.openai("test-model", max_tokens=300)([], [])
        self.connect.assert_called_once_with("api.openai.com", timeout=30)
        _, path, body, headers = self.conn.request.call_args.args
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer test-openai-value")
        self.assertNotIn("thinking", json.loads(body))
        self.assertEqual(json.loads(body)["max_completion_tokens"], 300)

    async def test_errors_do_not_echo_data_or_follow_redirects(self):
        for status in (302, 401, 402, 429, 500):
            self.response.status = status
            self.response.read.return_value = b"private-response"
            with self.assertRaises(ChatError) as ctx:
                await ChatClient.deepseek()([], [])
            self.assertIn(str(status), str(ctx.exception))
            self.assertNotIn("private", str(ctx.exception))
        self.assertEqual(self.connect.call_count, 5)
        self.response.read.assert_not_called()

    async def test_transport_error_redaction(self):
        self.conn.request.side_effect = TimeoutError("private-timeout")
        with self.assertRaises(ChatError) as ctx:
            await ChatClient.deepseek()([], [])
        self.assertNotIn("private", str(ctx.exception))
        self.conn.close.assert_called_once()

    def test_key_file_and_missing_key(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ChatClient.deepseek()
            path = Path(tmp) / "fixture"
            path.write_text("file-test-secret\n", encoding="utf-8-sig")
            client = ChatClient.deepseek(key_file=path)
            self.assertNotIn("file-test-secret", repr(client))
            path.write_text("line one\nline two", encoding="utf-8")
            with self.assertRaises(ValueError):
                ChatClient.deepseek(key_file=path)

    async def test_inventory_checks_real_calls_and_total(self):
        calls = [
            {
                "type": "function",
                "id": sku,
                "function": {"name": "stock", "arguments": json.dumps({"sku": sku})},
            }
            for sku in ("tea", "mug", "bag")
        ]
        first = {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {"role": "assistant", "tool_calls": calls},
                }
            ]
        }
        answer = {
            "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": "23"}}
            ]
        }
        self.response.read.side_effect = [
            json.dumps(first),
            json.dumps(answer),
            json.dumps(answer),
        ]
        session = await inventory(ChatClient.deepseek())
        self.assertEqual(session.answer, "23")
        self.assertEqual(len(session.trace["tools"]), 5)
        with self.assertRaises(ChatError):
            await inventory(ChatClient.deepseek())
