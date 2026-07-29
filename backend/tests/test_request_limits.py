import httpx
import pytest

from studio.api.request_limits import RequestBodyLimitMiddleware
from studio.core.config import Settings


async def _echo_body(scope, receive, send):
    received = 0
    while True:
        message = await receive()
        received += len(message.get("body", b""))
        if not message.get("more_body", False):
            break
    body = str(received).encode("ascii")
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-length", str(len(body)).encode("ascii"))],
        }
    )
    await send({"type": "http.response.body", "body": body})


@pytest.mark.asyncio
async def test_request_body_limit_rejects_declared_and_streamed_overages():
    application = RequestBodyLimitMiddleware(
        _echo_body,
        settings=Settings(request_max_bytes=1024),
    )
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        declared = await client.post("/json", content=b"x" * 1025)
        assert declared.status_code == 413
        assert declared.json()["detail"]["limit_bytes"] == 1024

        async def streamed():
            yield b"x" * 600
            yield b"y" * 600

        chunked = await client.post("/json", content=streamed())
        assert chunked.status_code == 413
