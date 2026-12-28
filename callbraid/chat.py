"""Small non-streaming Chat Completions clients with fixed HTTPS destinations."""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .core import _number

_ROUTES = {
    "deepseek": ("api.deepseek.com", "/chat/completions", "DEEPSEEK_API_KEY"),
    "openai": ("api.openai.com", "/v1/chat/completions", "OPENAI_API_KEY"),
}
_MAX_RESPONSE = 4 * 1024 * 1024


class ChatError(RuntimeError):
    """A provider error with no raw headers or response body."""


def _load_key(provider: str, key_file: Path | None) -> str:
    variable = _ROUTES[provider][2]
    if key_file is None:
        return os.environ.get(variable, "").strip()
    try:
        return Path(key_file).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        raise ValueError("Cannot read the API key file as UTF-8") from None


@dataclass(frozen=True, slots=True)
class ChatClient:
    """Use deepseek() or openai() with a provider-specific environment variable."""

    provider: str
    model: str
    _key: str = field(repr=False)
    max_tokens: int = 512
    socket_timeout: float = 30

    def __post_init__(self):
        if self.provider not in _ROUTES:
            raise ValueError("unsupported provider")
        if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", self.model):
            raise ValueError("invalid model name")
        if not re.fullmatch(r"[!-~]{10,512}", self._key):
            raise ValueError(
                f"Set {_ROUTES[self.provider][2]} or supply a single key in a file"
            )
        _number(self.max_tokens, "max_tokens", integer=True, minimum=1)
        _number(self.socket_timeout, "socket_timeout", minimum=0.01)

    @classmethod
    def deepseek(cls, *, key_file: Path | None = None, max_tokens=512, socket_timeout=30):
        return cls(
            "deepseek",
            "deepseek-flash",
            _load_key("deepseek", key_file),
            max_tokens,
            socket_timeout,
        )

    @classmethod
    def openai(
        cls, model: str, *, key_file: Path | None = None, max_tokens=512, socket_timeout=30
    ):
        return cls("openai", model, _load_key("openai", key_file), max_tokens, socket_timeout)

    async def __call__(self, messages: list[dict], tools: list[dict]) -> dict:
        payload = dict(model=self.model, messages=messages, stream=False)
        if tools:
            payload["tools"] = tools
        if self.provider == "deepseek":
            payload.update(thinking={"type": "disabled"}, max_tokens=self.max_tokens)
        else:
            payload["max_completion_tokens"] = self.max_tokens
        body = json.dumps(payload, ensure_ascii=True, allow_nan=False).encode()
        return await asyncio.to_thread(self._post, body)

    def _post(self, body: bytes) -> dict:
        host, path, _ = _ROUTES[self.provider]
        # A single HTTPS request. Do not follow redirects or retry billed requests.
        conn = http.client.HTTPSConnection(host, timeout=self.socket_timeout)
        try:
            conn.request(
                "POST",
                path,
                body,
                {
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    "User-Agent": "CallBraid/0.6",
                },
            )
            response = conn.getresponse()
            if response.status != 200:
                hint = {
                    401: "check credentials",
                    402: "insufficient balance",
                    429: "rate limited",
                }.get(response.status, "request failed")
                raise ChatError(f"{self.provider} HTTP {response.status}: {hint}")
            data = response.read(_MAX_RESPONSE + 1)
            if len(data) > _MAX_RESPONSE:
                raise ChatError("provider response exceeds 4 MiB")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ChatError("expected a JSON object")
            return result
        except TimeoutError:
            raise ChatError(f"{self.provider} socket timed out") from None
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise ChatError(f"{self.provider} connection or decoding failure") from None
        finally:
            conn.close()
