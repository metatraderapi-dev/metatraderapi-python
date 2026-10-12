"""Print quotes, trades and the stream link state.

MTAPI_KEY=... MTAPI_ID=... python examples/stream_quotes.py EURUSD GBPUSD
"""

import asyncio
import os
import sys

from metatraderapi import FrameType, Stream


async def main(symbols):
    async with Stream(os.environ["MTAPI_KEY"], os.environ["MTAPI_ID"]) as stream:
        for symbol in symbols:
            await stream.subscribe(symbol)
        async for frame in stream:
            if frame.type == FrameType.QUOTE:
                print(frame.data["symbol"], frame.data["bid"], frame.data["ask"])
            elif frame.type == FrameType.TRADE:
                print(
                    "deal",
                    frame.data["deal"],
                    frame.data["entry"],
                    frame.data["symbol"],
                    frame.data["profit"],
                )
            elif frame.type == FrameType.HEARTBEAT and stream.heartbeat_state != "connected":
                print("stream link:", stream.heartbeat_state)


asyncio.run(main(sys.argv[1:] or ["EURUSD"]))
