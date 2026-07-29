"""Server-sent events: live job/media/revision/render updates."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from studio.api.deps import AuthenticatedUser, get_current_user, require_stream_user

router = APIRouter(tags=["events"])


@router.get("/events")
async def events_stream(
    request: Request,
    _user: AuthenticatedUser = Depends(require_stream_user),
):
    hub = request.app.state.eventhub
    q = hub.subscribe()

    async def gen():
        try:
            yield ": connected\n\n"
            last_auth_check = asyncio.get_running_loop().time()
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=15)
                    now = asyncio.get_running_loop().time()
                    if now - last_auth_check >= 15:
                        try:
                            await get_current_user(request)
                        except HTTPException:
                            break
                        last_auth_check = now
                    yield f"data: {payload}\n\n"
                except TimeoutError:
                    try:
                        await get_current_user(request)
                    except HTTPException:
                        break
                    last_auth_check = asyncio.get_running_loop().time()
                    yield ": keepalive\n\n"
        finally:
            hub.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
