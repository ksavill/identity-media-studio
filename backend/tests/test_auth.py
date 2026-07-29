import asyncio
import time

import httpx
import pytest
import sqlalchemy as sa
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
from studio.db.models import AuditEvent, User, UserRole
from studio.services.auth import (
    is_email_identifier,
    normalize_account_identifier,
    seed_initial_admin,
)
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


def test_account_identifiers_accept_usernames_and_emails():
    assert normalize_account_identifier("  KSavill  ") == "ksavill"
    assert normalize_account_identifier(" Person@Example.TEST ") == "person@example.test"
    assert is_email_identifier("person@example.test") is True
    assert is_email_identifier("ksavill") is False
    for invalid in ("ab", "has spaces", "-starts-with-punctuation", "name/segment"):
        with pytest.raises(ValueError, match="username or email"):
            normalize_account_identifier(invalid)


async def test_bare_username_account_creation_and_login(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            admin_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert admin_login.status_code == 200, admin_login.text
            created = await client.post(
                "/api/v1/auth/users",
                json={
                    "email": "ksavill",
                    "password": "username-test-password",
                    "role": "admin",
                    "must_change_password": False,
                },
            )
            assert created.status_code == 201, created.text
            assert created.json()["email"] == "ksavill"
            assert created.json()["role"] == "admin"

            invalid = await client.post(
                "/api/v1/auth/users",
                json={
                    "email": "invalid username",
                    "password": "username-test-password",
                },
            )
            assert invalid.status_code == 400
            assert "username or email" in invalid.text

            assert (await client.post("/api/v1/auth/logout")).status_code == 204
            username_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "KSAVILL", "password": "username-test-password"},
            )
            assert username_login.status_code == 200, username_login.text
            assert username_login.json()["user"]["email"] == "ksavill"


async def test_bootstrap_never_reactivates_or_repromotes_existing_account(
    session_factory,
    settings,
):
    async with session_factory() as session:
        seeded = await seed_initial_admin(session, settings)
        assert seeded is not None
        seeded.role = UserRole.MEMBER
        seeded.is_active = False
        seeded.must_change_password = False
        password_hash = seeded.password_hash
        await session.commit()

    async with session_factory() as session:
        existing = await seed_initial_admin(session, settings)
        assert existing is not None
        assert existing.role == UserRole.MEMBER
        assert existing.is_active is False
        assert existing.must_change_password is False
        assert existing.password_hash == password_hash
        assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1


def test_password_hash_and_signed_tokens():
    encoded = hash_password("a-correct-horse-battery")
    assert encoded.startswith("scrypt$")
    assert verify_password("a-correct-horse-battery", encoded)
    assert not verify_password("wrong-password", encoded)

    settings = get_settings()
    import uuid

    subject = uuid.uuid4()
    session_id = uuid.uuid4()
    token = create_token(
        settings,
        subject,
        token_type="realtime",
        lifetime_seconds=60,
        session_id=session_id,
    )
    claims = decode_token(settings, token, token_type="realtime")
    assert claims.subject == subject
    assert claims.session_id == session_id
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
            assert health.headers["x-content-type-options"] == "nosniff"
            assert health.headers["x-frame-options"] == "DENY"
            assert "frame-ancestors 'none'" in health.headers["content-security-policy"]
            assert "microphone=(self)" in health.headers["permissions-policy"]
            assert "strict-transport-security" not in health.headers
            assert health.json()["db_pool_capacity"] >= 1
            live = await client.get("/api/v1/health/live")
            assert live.status_code == 200
            ready = await client.get("/api/v1/health/ready")
            assert ready.status_code == 200, ready.text
            readiness = ready.json()
            assert readiness["status"] == "ready"
            assert set(readiness["dependencies"]) == {
                "database",
                "storage",
                "ffmpeg",
                "ffprobe",
            }
            assert all(
                dependency["status"] == "ready"
                for dependency in readiness["dependencies"].values()
            )
            assert readiness["engines"]
            assert "asr" in readiness["capabilities"]
            assert "replacement" in readiness["capabilities"]
            original_storage_check = application.state.storage.check_ready

            def unavailable_storage():
                raise RuntimeError("simulated unavailable storage")

            application.state.storage.check_ready = unavailable_storage
            unavailable = await client.get("/api/v1/health/ready")
            assert unavailable.status_code == 503
            assert unavailable.json()["status"] == "not_ready"
            assert (
                unavailable.json()["dependencies"]["storage"]["status"]
                == "unavailable"
            )
            assert (await client.get("/api/v1/health/live")).status_code == 200
            application.state.storage.check_ready = original_storage_check
            assert (await client.get("/api/v1/metrics")).status_code == 401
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


async def test_session_inventory_remote_revocation_and_account_disable(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers={"User-Agent": "Studio workstation A"},
            ) as first,
            httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers={"User-Agent": "Studio workstation B"},
            ) as second,
        ):
            credentials = {
                "email": "admin@studio.test",
                "password": "test-admin-password",
            }
            assert (await first.post("/api/v1/auth/login", json=credentials)).status_code == 200
            assert (await second.post("/api/v1/auth/login", json=credentials)).status_code == 200

            inventory = await first.get("/api/v1/auth/sessions?all_users=true")
            assert inventory.status_code == 200, inventory.text
            active = [
                item
                for item in inventory.json()
                if item["user_email"] == "admin@studio.test" and item["status"] == "active"
            ]
            assert len(active) == 2
            assert sum(item["current"] for item in active) == 1
            assert {item["user_agent"] for item in active} == {
                "Studio workstation A",
                "Studio workstation B",
            }
            assert all(len(item["network_hash"]) == 32 for item in active)
            assert all("127.0.0.1" not in item["network_hash"] for item in active)

            remote = next(item for item in active if not item["current"])
            revoked = await first.delete(f"/api/v1/auth/sessions/{remote['id']}")
            assert revoked.status_code == 204, revoked.text
            denied = await second.get("/api/v1/auth/me")
            assert denied.status_code == 401
            refreshed = await first.get("/api/v1/auth/sessions")
            revoked_row = next(
                item for item in refreshed.json() if item["id"] == remote["id"]
            )
            assert revoked_row["status"] == "revoked"
            assert revoked_row["revoke_reason"] == "user remote revocation"

            member = await first.post(
                "/api/v1/auth/users",
                json={
                    "email": "session-member@example.com",
                    "password": "temporary-password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert member.status_code == 201, member.text
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as member_client:
                member_login = await member_client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "session-member@example.com",
                        "password": "temporary-password",
                    },
                )
                assert member_login.status_code == 200
                disabled = await first.patch(
                    f"/api/v1/auth/users/{member.json()['id']}",
                    json={"is_active": False},
                )
                assert disabled.status_code == 200, disabled.text
                assert (await member_client.get("/api/v1/auth/me")).status_code == 401

            current = next(item for item in active if item["current"])
            assert (
                await first.delete(f"/api/v1/auth/sessions/{current['id']}")
            ).status_code == 204
            assert (await first.get("/api/v1/auth/me")).status_code == 401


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


async def test_login_brute_force_limit_is_shared_and_privacy_bounded(
    session_factory,
    settings,
    monkeypatch,
):
    monkeypatch.setattr(settings, "login_account_limit", 3)
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            body = {
                "email": "admin@studio.test",
                "password": "wrong-password",
            }
            for _ in range(3):
                assert (await client.post("/api/v1/auth/login", json=body)).status_code == 401
            blocked = await client.post("/api/v1/auth/login", json=body)
            assert blocked.status_code == 429
            assert blocked.json()["detail"]["code"] == "rate_limit_exceeded"
            assert int(blocked.headers["retry-after"]) > 0
            assert blocked.headers["ratelimit-remaining"] == "0"

    async with session_factory() as session:
        events = (
            (
                await session.execute(
                    sa.select(AuditEvent).where(
                        AuditEvent.action == "login_rate_limited"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        assert "admin@studio.test" not in str(events[0].details)
        assert "127.0.0.1" not in str(events[0].details)


async def test_authenticated_api_limit_returns_standard_window_headers(
    session_factory,
    settings,
    monkeypatch,
):
    monkeypatch.setattr(settings, "api_rate_limit_requests", 2)
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200
            first = await client.get("/api/v1/projects")
            second = await client.get("/api/v1/projects")
            blocked = await client.get("/api/v1/projects")
            assert first.status_code == second.status_code == 200
            assert first.headers["ratelimit-limit"] == "2"
            assert second.headers["ratelimit-remaining"] == "0"
            assert blocked.status_code == 429
            assert blocked.json()["detail"]["code"] == "rate_limit_exceeded"
