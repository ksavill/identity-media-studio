import asyncio
import time

import httpx
import pytest
from starlette.requests import Request

from studio.api.deps import require_stream_user
from studio.api.routes import auth as auth_routes
from studio.core.config import get_settings
from studio.core.security import (
    AuthenticationError,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


def test_password_hash_and_signed_tokens():
    encoded = hash_password("a-correct-horse-battery")
    assert encoded.startswith("scrypt$")
    assert verify_password("a-correct-horse-battery", encoded)
    assert not verify_password("wrong-password", encoded)

    settings = get_settings()
    import uuid

    subject = uuid.uuid4()
    token = create_token(settings, subject, token_type="realtime", lifetime_seconds=60)
    assert decode_token(settings, token, token_type="realtime").subject == subject
    with pytest.raises(AuthenticationError):
        decode_token(settings, token + "tampered", token_type="realtime")


async def test_seeded_admin_login_account_management_and_password_gate(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/api/v1/health")
            assert health.status_code == 200
            assert "server-timing" in health.headers
            assert health.json()["db_pool_capacity"] >= 1
            assert (await client.get("/api/v1/projects")).status_code == 401
            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": "admin@studio.test", "password": "wrong-password"},
                )
            ).status_code == 401

            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "ADMIN@STUDIO.TEST", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            assert login.json()["user"]["role"] == "admin"
            assert (await client.get("/api/v1/auth/me")).status_code == 200
            ticket = await client.post("/api/v1/auth/realtime-token")
            assert ticket.status_code == 200
            assert decode_token(
                get_settings(), ticket.json()["token"], token_type="realtime"
            ).subject

            member = await client.post(
                "/api/v1/auth/users",
                json={
                    "email": "member@example.com",
                    "password": "temporary-password",
                    "role": "member",
                    "must_change_password": True,
                },
            )
            assert member.status_code == 201, member.text

            assert (await client.post("/api/v1/auth/logout")).status_code == 204
            assert (await client.get("/api/v1/auth/me")).status_code == 401
            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": "member@example.com", "password": "temporary-password"},
                )
            ).status_code == 200
            assert (await client.get("/api/v1/projects")).status_code == 403
            changed = await client.post(
                "/api/v1/auth/change-password",
                json={
                    "current_password": "temporary-password",
                    "new_password": "member-new-password",
                },
            )
            assert changed.status_code == 200, changed.text
            assert changed.json()["must_change_password"] is False
            assert (await client.get("/api/v1/projects")).status_code == 200
            assert (await client.get("/api/v1/auth/users")).status_code == 403


async def test_stream_auth_releases_connection_before_response(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200
            cookie_name = get_settings().auth_cookie_name
            cookie = client.cookies.get(cookie_name)
            request = Request(
                {
                    "type": "http",
                    "app": application,
                    "headers": [(b"cookie", f"{cookie_name}={cookie}".encode())],
                }
            )
            pool = application.state.db_engine.sync_engine.pool
            before = pool.checkedout()
            user = await require_stream_user(request)
            assert user.email == "admin@studio.test"
            assert pool.checkedout() == before


async def test_password_verification_does_not_block_api(session_factory, monkeypatch):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        original = auth_routes.verify_password

        def slow_verify(password: str, encoded: str) -> bool:
            time.sleep(0.15)
            return original(password, encoded)

        monkeypatch.setattr(auth_routes, "verify_password", slow_verify)
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login_task = asyncio.create_task(
                client.post(
                    "/api/v1/auth/login",
                    json={"email": "admin@studio.test", "password": "test-admin-password"},
                )
            )
            await asyncio.sleep(0.02)
            assert not login_task.done()
            assert (await client.get("/api/v1/health")).status_code == 200
            assert (await login_task).status_code == 200
