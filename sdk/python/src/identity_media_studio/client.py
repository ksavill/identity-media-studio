"""Typed clients that preserve Studio authentication and idempotency semantics."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import httpx

JsonObject = dict[str, Any]
JobTerminalStatus = Literal["succeeded", "failed", "canceled"]


class StudioAPIError(RuntimeError):
    """A bounded, token-safe Studio API failure."""

    def __init__(
        self,
        status_code: int,
        detail: Any,
        *,
        request_id: str | None = None,
    ):
        self.status_code = status_code
        self.detail = detail
        self.request_id = request_id
        suffix = f" (request {request_id})" if request_id else ""
        super().__init__(f"Studio returned {status_code}: {detail}{suffix}")


def _base_url(value: str) -> str:
    return value.rstrip("/") + "/api/v1/"


def _detail(response: httpx.Response) -> Any:
    if not response.content:
        return None
    try:
        payload = response.json()
    except ValueError:
        return response.text[:2000]
    if isinstance(payload, dict) and "detail" in payload:
        return payload["detail"]
    return payload


def _idempotency_key(prefix: str) -> str:
    return f"sdk-{prefix}-{uuid.uuid4()}"


class StudioClient:
    """Synchronous Studio client. Safe to use as a context manager."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not token:
            raise ValueError("Studio API token is required")
        self._client = httpx.Client(
            base_url=_base_url(base_url),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "identity-media-studio-python/0.1.0",
            },
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> StudioClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        idempotency_key: str | None = None,
    ) -> Any:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        response = self._client.request(
            method,
            path.lstrip("/"),
            params=params,
            json=json,
            headers=headers,
        )
        if response.is_error:
            raise StudioAPIError(
                response.status_code,
                _detail(response),
                request_id=response.headers.get("x-request-id"),
            )
        return response.json() if response.content else None

    def list_projects(self) -> list[JsonObject]:
        return self.request("GET", "projects")

    def create_project(
        self,
        name: str,
        *,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return self.request(
            "POST",
            "projects",
            json={"name": name, "description": description},
            idempotency_key=idempotency_key or _idempotency_key("project"),
        )

    def list_media(self, project_id: str | uuid.UUID) -> list[JsonObject]:
        return self.request("GET", f"projects/{project_id}/media")

    def upload_media(
        self,
        project_id: str | uuid.UUID,
        path: str | Path,
        *,
        keep_video: bool = False,
        privacy_mode: str = "preserve",
    ) -> JsonObject:
        source = Path(path)
        with source.open("rb") as handle:
            response = self._client.post(
                f"projects/{project_id}/media",
                data={
                    "display_name": source.name,
                    "keep_video": str(keep_video).lower(),
                    "privacy_mode": privacy_mode,
                },
                files={"file": (source.name, handle, "application/octet-stream")},
            )
        if response.is_error:
            raise StudioAPIError(
                response.status_code,
                _detail(response),
                request_id=response.headers.get("x-request-id"),
            )
        return response.json()

    def process_media(
        self,
        media_id: str | uuid.UUID,
        preset: str,
        *,
        params: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return self.request(
            "POST",
            f"media/{media_id}/process",
            json={"preset": preset, "params": dict(params or {})},
            idempotency_key=idempotency_key or _idempotency_key("process"),
        )

    def list_jobs(self) -> list[JsonObject]:
        return self.request("GET", "jobs")

    def get_job(self, job_id: str | uuid.UUID) -> JsonObject:
        return self.request("GET", f"jobs/{job_id}")

    def wait_for_job(
        self,
        job_id: str | uuid.UUID,
        *,
        timeout: float = 900.0,
        poll_interval: float = 1.0,
    ) -> JsonObject:
        deadline = time.monotonic() + timeout
        while True:
            job = self.get_job(job_id)
            if job.get("status") in {"succeeded", "failed", "canceled"}:
                return job
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Studio job {job_id} did not finish within {timeout}s")
            time.sleep(max(0.05, poll_interval))

    def list_identities(
        self,
        *,
        query: str | None = None,
        project_id: str | uuid.UUID | None = None,
        limit: int = 100,
    ) -> list[JsonObject]:
        params: JsonObject = {"limit": limit}
        if query:
            params["q"] = query
        if project_id:
            params["project_id"] = str(project_id)
        return self.request("GET", "identities", params=params)

    def get_identity(self, identity_id: str | uuid.UUID) -> JsonObject:
        return self.request("GET", f"identities/{identity_id}")

    def resolve_external_identity_id(
        self,
        system: str,
        value: str,
        *,
        namespace: str = "default",
    ) -> JsonObject:
        return self.request(
            "GET",
            "identity-external-ids/resolve",
            params={"system": system, "namespace": namespace, "value": value},
        )

    def add_external_identity_id(
        self,
        identity_id: str | uuid.UUID,
        *,
        system: str,
        value: str,
        namespace: str = "default",
        url: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        verified: bool = False,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return self.request(
            "POST",
            f"identities/{identity_id}/external-ids",
            json={
                "system": system,
                "namespace": namespace,
                "value": value,
                "url": url,
                "metadata_json": dict(metadata or {}),
                "verified": verified,
            },
            idempotency_key=idempotency_key or _idempotency_key("external-identity-id"),
        )

    def list_face_replacements(
        self,
        *,
        project_id: str | uuid.UUID | None = None,
    ) -> list[JsonObject]:
        params = {"project_id": str(project_id)} if project_id else None
        return self.request("GET", "face-replacements", params=params)

    def get_face_replacement(self, request_id: str | uuid.UUID) -> JsonObject:
        return self.request("GET", f"face-replacements/{request_id}")

    def execute_face_replacement(
        self,
        request_id: str | uuid.UUID,
        *,
        engine: str | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return self.request(
            "POST",
            f"face-replacements/{request_id}/execute",
            json={"engine": engine},
            idempotency_key=idempotency_key or _idempotency_key("face-replacement"),
        )

    def list_workflow_recipes(
        self,
        *,
        project_id: str | uuid.UUID | None = None,
        active: bool | None = None,
    ) -> list[JsonObject]:
        params: JsonObject = {}
        if project_id:
            params["project_id"] = str(project_id)
        if active is not None:
            params["active"] = active
        return self.request("GET", "automation/recipes", params=params)

    def create_workflow_recipe(
        self,
        project_id: str | uuid.UUID,
        name: str,
        steps: list[JsonObject],
        *,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return self.request(
            "POST",
            "automation/recipes",
            json={
                "project_id": str(project_id),
                "name": name,
                "description": description,
                "steps": steps,
            },
            idempotency_key=idempotency_key or _idempotency_key("workflow-recipe"),
        )

    def run_workflow_recipe(
        self,
        recipe_id: str | uuid.UUID,
        *,
        target_media_id: str | uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return self.request(
            "POST",
            f"automation/recipes/{recipe_id}/runs",
            json={
                "target_media_id": (str(target_media_id) if target_media_id is not None else None)
            },
            idempotency_key=idempotency_key or _idempotency_key("workflow-run"),
        )

    def list_workflow_runs(
        self,
        *,
        recipe_id: str | uuid.UUID | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[JsonObject]:
        params: JsonObject = {"limit": limit}
        if recipe_id:
            params["recipe_id"] = str(recipe_id)
        if status:
            params["status"] = status
        return self.request("GET", "automation/runs", params=params)


class AsyncStudioClient:
    """Async Studio client with the same core surface as :class:`StudioClient`."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not token:
            raise ValueError("Studio API token is required")
        self._client = httpx.AsyncClient(
            base_url=_base_url(base_url),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "identity-media-studio-python/0.1.0",
            },
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> AsyncStudioClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        idempotency_key: str | None = None,
    ) -> Any:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        response = await self._client.request(
            method,
            path.lstrip("/"),
            params=params,
            json=json,
            headers=headers,
        )
        if response.is_error:
            raise StudioAPIError(
                response.status_code,
                _detail(response),
                request_id=response.headers.get("x-request-id"),
            )
        return response.json() if response.content else None

    async def list_projects(self) -> list[JsonObject]:
        return await self.request("GET", "projects")

    async def create_project(
        self,
        name: str,
        *,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "POST",
            "projects",
            json={"name": name, "description": description},
            idempotency_key=idempotency_key or _idempotency_key("project"),
        )

    async def list_media(self, project_id: str | uuid.UUID) -> list[JsonObject]:
        return await self.request("GET", f"projects/{project_id}/media")

    async def process_media(
        self,
        media_id: str | uuid.UUID,
        preset: str,
        *,
        params: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "POST",
            f"media/{media_id}/process",
            json={"preset": preset, "params": dict(params or {})},
            idempotency_key=idempotency_key or _idempotency_key("process"),
        )

    async def get_job(self, job_id: str | uuid.UUID) -> JsonObject:
        return await self.request("GET", f"jobs/{job_id}")

    async def wait_for_job(
        self,
        job_id: str | uuid.UUID,
        *,
        timeout: float = 900.0,
        poll_interval: float = 1.0,
    ) -> JsonObject:
        deadline = time.monotonic() + timeout
        while True:
            job = await self.get_job(job_id)
            if job.get("status") in {"succeeded", "failed", "canceled"}:
                return job
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Studio job {job_id} did not finish within {timeout}s")
            await asyncio.sleep(max(0.05, poll_interval))

    async def list_identities(
        self,
        *,
        query: str | None = None,
        project_id: str | uuid.UUID | None = None,
        limit: int = 100,
    ) -> list[JsonObject]:
        params: JsonObject = {"limit": limit}
        if query:
            params["q"] = query
        if project_id:
            params["project_id"] = str(project_id)
        return await self.request("GET", "identities", params=params)

    async def resolve_external_identity_id(
        self,
        system: str,
        value: str,
        *,
        namespace: str = "default",
    ) -> JsonObject:
        return await self.request(
            "GET",
            "identity-external-ids/resolve",
            params={"system": system, "namespace": namespace, "value": value},
        )

    async def add_external_identity_id(
        self,
        identity_id: str | uuid.UUID,
        *,
        system: str,
        value: str,
        namespace: str = "default",
        url: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        verified: bool = False,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "POST",
            f"identities/{identity_id}/external-ids",
            json={
                "system": system,
                "namespace": namespace,
                "value": value,
                "url": url,
                "metadata_json": dict(metadata or {}),
                "verified": verified,
            },
            idempotency_key=idempotency_key or _idempotency_key("external-identity-id"),
        )

    async def run_workflow_recipe(
        self,
        recipe_id: str | uuid.UUID,
        *,
        target_media_id: str | uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await self.request(
            "POST",
            f"automation/recipes/{recipe_id}/runs",
            json={
                "target_media_id": (str(target_media_id) if target_media_id is not None else None)
            },
            idempotency_key=idempotency_key or _idempotency_key("workflow-run"),
        )
