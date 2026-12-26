"""A small bridge for Chat Completions style function tool calls."""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass

from .adaptive import Adaptive
from .core import Run, Tool, _label, run


@dataclass
class Batch:
    """Ordered messages for the model, kept separate from the report."""

    messages: list[dict[str, str]]
    run: Run


def _object(fields):
    obj = dict(fields)
    if len(obj) != len(fields):
        raise ValueError("duplicate argument key")
    return obj


def _reject_constant(_):
    raise ValueError("non-finite JSON number")


def _bind(handler, args):
    try:
        inspect.signature(handler).bind(**args)
    except (TypeError, ValueError):
        raise ValueError("arguments do not match the registered handler") from None

    async def call(_):
        value = await handler(**args)
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, allow_nan=False)

    return call


async def dispatch(
    calls: Sequence[dict],
    handlers: Mapping[str, Callable[..., Awaitable]],
    *,
    workers: int = 4,
    adaptive: Adaptive | None = None,
    limits: Mapping[str, int] | None = None,
    timeout: float | None = None,  # noqa: ASYNC109 - per call, not a batch deadline
) -> Batch:
    """Run a batch of independent, pre-authorized calls in model request order.

    Keys in limits are function names. Validate argument values, access rights
    and side effects in your handlers. No code is looked up outside handlers.
    """
    ids, tools = [], []
    for index, item in enumerate(calls, 1):
        try:
            key = item["id"]
            _label(key)
            fn = item["function"]
            name = fn["name"]
            _label(name)
            if item["type"] != "function" or key in ids or name not in handlers:
                raise ValueError(
                    f"unregistered function, bad type or duplicate id at call {index}"
                )
            if not isinstance(fn["arguments"], str):
                raise ValueError("expected JSON text")
            args = json.loads(
                fn["arguments"],
                object_pairs_hook=_object,
                parse_constant=_reject_constant,
            )
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
            json.dumps(args, allow_nan=False)
        except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
            raise ValueError(f"invalid or unregistered tool call at position {index}") from None
        ids.append(key)
        tools.append(
            Tool(
                f"{index}. {name}",
                _bind(handlers[name], args),
                pool=name if limits and name in limits else None,
                timeout=timeout,
            )
        )
    result = await run(
        tools, workers=workers, limits=limits, title="Agent tool calls", adaptive=adaptive
    )
    messages = []
    for key, row in zip(ids, result.trace["tools"], strict=True):
        if row["status"] == "ok":
            content = result.values[row["name"]]
        else:
            content = json.dumps({"error": row["attempts"][-1]["error"]})
        messages.append({"role": "tool", "tool_call_id": key, "content": content})
    return Batch(messages, result)
