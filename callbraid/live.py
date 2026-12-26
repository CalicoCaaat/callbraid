"""Opt-in real model smoke test. All inventory data is fictional."""

import asyncio
import re

from .agent import Session, agent
from .chat import ChatClient, ChatError

_INVENTORY = {"tea": 12, "mug": 7, "bag": 4}
_SCHEMA = {
    "type": "function",
    "function": {
        "name": "stock",
        "description": "Return the current quantity of one SKU at the demo store.",
        "parameters": {
            "type": "object",
            "properties": {"sku": {"type": "string", "enum": list(_INVENTORY)}},
            "required": ["sku"],
            "additionalProperties": False,
        },
    },
}
_PROMPT = (
    "Use the stock function to look up tea, mug and bag. "
    "In your first response issue three independent function calls together, one per SKU. "
    "Once you have all quantities, add them. Reply with only the integer total."
)


async def inventory(client: ChatClient, workers=3, *, adaptive=None) -> Session:
    seen = []

    async def stock(*, sku):
        if sku not in _INVENTORY or sku in seen:
            raise ValueError("invalid SKU")
        seen.append(sku)
        await asyncio.sleep(0.12)
        return {"sku": sku, "quantity": _INVENTORY[sku]}

    session = await agent(
        _PROMPT,
        model=client,
        tools=[_SCHEMA],
        handlers={"stock": stock},
        workers=workers,
        adaptive=adaptive,
        max_requests=4,
        max_calls=3,
    )
    expected = sum(_INVENTORY.values())
    if (
        not session.ok
        or set(seen) != set(_INVENTORY)
        or not re.fullmatch(str(expected), (session.answer or "").strip())
    ):
        raise ChatError(
            "inventory check failed: expected three distinct lookups and the correct total"
        )
    session.trace["title"] = f"{client.model} · Inventory check"
    return session
