"""Paid example. Run explicitly with DEEPSEEK_API_KEY set in your environment."""

import asyncio

from callbraid import ChatClient, agent, analyze


async def convert(*, grams: int):
    if type(grams) is not int or not (0 <= grams <= 100000):
        raise ValueError("invalid weight")
    return {"kilograms": grams / 1000}


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "convert",
            "description": "Convert a parcel weight from grams to kilograms.",
            "parameters": {
                "type": "object",
                "properties": {"grams": {"type": "integer", "minimum": 0, "maximum": 100000}},
                "required": ["grams"],
                "additionalProperties": False,
            },
        },
    }
]


async def main():
    session = await agent(
        "Use convert for each parcel (750 g and 2350 g) in parallel. Give the total in kg.",
        model=ChatClient.deepseek(),
        tools=TOOLS,
        handlers={"convert": convert},
        workers=2,
        max_requests=3,
        max_calls=2,
        tool_timeout=3,
    )
    if not session.ok:
        raise SystemExit(session.stop_reason)
    print(session.answer)
    print(analyze(session.trace)["model"])


if __name__ == "__main__":
    asyncio.run(main())
