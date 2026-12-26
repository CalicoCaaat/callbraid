"""Simulate a model asking for two lookups in one turn. No network access."""

import asyncio
import json
from pathlib import Path

from callbraid import dispatch, render


async def stock(*, sku: str):
    inventory = {"mug": 12, "hat": 3}
    if sku not in inventory:
        raise ValueError("Unknown item")
    await asyncio.sleep(0.05)
    return {"sku": sku, "available": inventory[sku]}


async def main():
    # In a live loop this is the assistant message's tool_calls array.
    calls = [
        {
            "id": f"call_{i}",
            "type": "function",
            "function": {"name": "stock", "arguments": json.dumps({"sku": sku})},
        }
        for i, sku in enumerate(["mug", "hat"])
    ]
    batch = await dispatch(calls, {"stock": stock}, limits={"stock": 2}, timeout=2)
    # Append these after the assistant's tool-call message in your chat history.
    print(json.dumps(batch.messages, indent=2))
    return render(batch.run.trace)


if __name__ == "__main__":
    out = Path("out")
    out.mkdir(exist_ok=True)
    (out / "stock.html").write_text(asyncio.run(main()), encoding="utf-8")
