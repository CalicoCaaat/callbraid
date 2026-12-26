"""Bounded model → tools → model loops with a single replayable timeline."""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from .adaptive import Adaptive, _controller
from .batch import dispatch
from .chat import ChatError
from .core import _number

Model = Callable[[list[dict], list[dict]], Awaitable[dict]]


@dataclass
class Session:
    """Only trace is intended for export. The final answer stays in memory."""

    answer: str | None = field(repr=False)
    trace: dict
    stop_reason: str

    @property
    def ok(self):
        return self.stop_reason == "stop"


def _definitions(tools, handlers):
    names = set()
    for item in tools:
        try:
            fn = item["function"]
            name = fn["name"]
            if (
                item["type"] != "function"
                or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", name)
                or name in names
                or not callable(handlers.get(name))
                or fn["parameters"]["type"] != "object"
            ):
                raise ValueError("invalid function registration")
        except (KeyError, TypeError):
            raise ValueError("invalid tool definition") from None
        names.add(name)
    if names != set(handlers):
        raise ValueError("register exactly one handler per function")


def _reply(response, remaining):
    try:
        choice = response["choices"][0]
        msg = choice["message"]
        reason = choice["finish_reason"]
        if msg["role"] != "assistant" or reason not in ("tool_calls", "stop"):
            raise ChatError("incomplete completion or unsupported finish reason")
        usage = response.get("usage") or {}
        counts = [usage.get(k) for k in ("prompt_tokens", "completion_tokens")]
        if any(n is not None and (type(n) is not int or n < 0) for n in counts):
            raise ChatError("invalid usage counters")
        calls = msg.get("tool_calls")
        text = msg.get("content")
        if calls is not None and not isinstance(calls, list):
            raise ChatError("malformed tool calls")
        if reason == "stop":
            if calls or not isinstance(text, str) or not text.strip():
                raise ChatError("expected a final text answer")
            return text, [], counts
        if not calls or (text is not None and not isinstance(text, str)):
            raise ChatError("expected function calls")
        if len(calls) > remaining:
            raise ChatError("tool call budget exceeded before dispatch")
        # Forward only fields used by the tool protocol.
        clean = [
            dict(
                id=c["id"],
                type=c["type"],
                function=dict(name=c["function"]["name"], arguments=c["function"]["arguments"]),
            )
            for c in calls
        ]
        return text, clean, counts
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ChatError("malformed chat response") from None


async def agent(
    prompt: str,
    *,
    model: Model,
    tools: list[dict],
    handlers: Mapping[str, Callable],
    workers: int = 4,
    adaptive: Adaptive | None = None,
    limits: Mapping[str, int] | None = None,
    tool_timeout: float = 10,
    max_requests: int = 4,
    max_calls: int = 12,
) -> Session:
    """Run independent calls per round. Stop on failed tools, without calling the model again."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("provide a nonempty prompt")
    for name, count in [
        ("workers", workers),
        ("max_requests", max_requests),
        ("max_calls", max_calls),
    ]:
        _number(count, name, integer=True, minimum=1)
    _number(tool_timeout, "tool_timeout", minimum=1e-6)
    handlers = dict(handlers)
    _definitions(tools, handlers)
    limits = dict(limits or {})
    for name, count in limits.items():
        if name not in handlers:
            raise ValueError("unknown pool")
        _number(count, "pool limit", integer=True, minimum=1)

    messages = [{"role": "user", "content": prompt}]
    rows = []
    turns = []
    trace = dict(
        version=1,
        title="Agent session",
        workers=workers,
        limits=limits,
        tools=rows,
        turns=turns,
    )
    dependencies = []
    used = 0
    origin = time.perf_counter()
    control = _controller(adaptive, workers, origin)

    def finish(answer, reason):
        if control:
            trace["adaptive"] = control.export()
        return Session(answer, trace, reason)

    def clock():
        return (time.perf_counter() - origin) * 1000

    for index in range(1, max_requests + 1):
        name = f"Model {index}"
        start = clock()
        response = await model(messages.copy(), tools)
        end = clock()
        text, calls, counts = _reply(response, max_calls - used)
        rows.append(
            dict(
                name=name,
                pool=None,
                needs=dependencies,
                status="ok",
                attempts=[dict(start=start, end=end, error=None)],
            )
        )
        turns.append(dict(name=name, prompt_tokens=counts[0], completion_tokens=counts[1]))
        if not calls:
            return finish(text, "stop")
        if index == max_requests:
            return finish(None, "request_limit")

        used += len(calls)
        messages.append(dict(role="assistant", content=text, tool_calls=calls))
        batch = await dispatch(
            calls,
            handlers,
            workers=workers,
            limits=limits,
            timeout=tool_timeout,
            adaptive=control,
        )
        offset = (batch.run._origin - origin) * 1000
        dependencies = []
        for row in batch.run.trace["tools"]:
            row["name"] = f"T{index}.{row['name']}"
            row["needs"] = [name]
            dependencies.append(row["name"])
            for attempt in row["attempts"]:
                for key in ("start", "end"):
                    attempt[key] += offset
            rows.append(row)
        if not batch.run.ok:
            return finish(None, "tool_error")
        messages.extend(batch.messages)
    raise AssertionError("unreachable")
