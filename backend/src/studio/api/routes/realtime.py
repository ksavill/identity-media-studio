"""Same-origin WebSocket relay from the API to the GPU worker.

The worker's realtime port stays private to the Compose network. Authentication remains
end-to-end: the browser sends a short-lived realtime ticket in its hello message and the
worker validates it before loading a voice model.
"""

import asyncio
import contextlib

import websockets
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosed

from studio.core.config import get_settings

router = APIRouter(tags=["realtime"])


@router.websocket("/realtime")
async def relay_realtime(client: WebSocket) -> None:
    await client.accept()
    settings = get_settings()
    try:
        async with websockets.connect(
            settings.realtime_worker_url,
            max_size=2**22,
            open_timeout=10,
        ) as worker:

            async def to_worker() -> None:
                while True:
                    message = await client.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    if message.get("text") is not None:
                        await worker.send(message["text"])
                    elif message.get("bytes") is not None:
                        await worker.send(message["bytes"])

            async def to_client() -> None:
                async for message in worker:
                    if isinstance(message, str):
                        await client.send_text(message)
                    else:
                        await client.send_bytes(message)

            tasks = {asyncio.create_task(to_worker()), asyncio.create_task(to_client())}
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except (WebSocketDisconnect, ConnectionClosed):
        pass
    except Exception:
        with contextlib.suppress(Exception):
            await client.send_json(
                {"type": "error", "message": "realtime GPU worker is unavailable"}
            )
    finally:
        with contextlib.suppress(Exception):
            await client.close()
