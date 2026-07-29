"""Provider-neutral DAM/MAM ingestion and delivery adapter contract."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol, runtime_checkable

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,499}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_PAGE = 500
_MAX_METADATA = 100


class ConnectorCapability(StrEnum):
    DISCOVER = "discover"
    INGEST = "ingest"
    DELIVER = "deliver"
    METADATA = "metadata"
    REVIEW = "review"
    WEBHOOKS = "webhooks"


@dataclass(frozen=True)
class ConnectorStatus:
    available: bool
    reason: str = ""
    guidance: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExternalMediaItem:
    """Secret-free external object identity and immutable version evidence."""

    external_id: str
    version: str
    name: str
    kind: str
    mime_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    modified_at: datetime | None = None
    parent_id: str | None = None
    metadata: dict[str, str | int | float | bool | None] = field(
        default_factory=dict
    )

    def validate(self) -> None:
        for label, value in (
            ("external_id", self.external_id),
            ("version", self.version),
        ):
            if not _IDENTIFIER.fullmatch(value):
                raise ValueError(f"{label} is missing or unsafe")
        if not self.name.strip() or len(self.name) > 400:
            raise ValueError("external media name must contain 1-400 characters")
        if self.kind not in {"unknown", "audio", "image", "video", "compound"}:
            raise ValueError("external media kind is unsupported")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("external media size cannot be negative")
        if self.sha256 is not None and not _SHA256.fullmatch(self.sha256):
            raise ValueError("external media SHA-256 must be lowercase hexadecimal")
        if self.parent_id is not None and not _IDENTIFIER.fullmatch(self.parent_id):
            raise ValueError("external parent ID is unsafe")
        if len(self.metadata) > _MAX_METADATA:
            raise ValueError("external metadata is limited to 100 fields")
        for key, value in self.metadata.items():
            if not key or len(key) > 100 or key.startswith("_"):
                raise ValueError("external metadata key is unsafe")
            if isinstance(value, str) and len(value) > 2_000:
                raise ValueError("external metadata string is too long")


@dataclass(frozen=True)
class ExternalMediaPage:
    items: tuple[ExternalMediaItem, ...]
    next_cursor: str | None = None

    def validate(self, *, requested_limit: int) -> None:
        if not 1 <= requested_limit <= _MAX_PAGE:
            raise ValueError("connector page limit must be between 1 and 500")
        if len(self.items) > requested_limit:
            raise ValueError("connector returned more records than requested")
        for item in self.items:
            item.validate()
        if self.next_cursor is not None and (
            not self.next_cursor or len(self.next_cursor) > 2_000
        ):
            raise ValueError("connector cursor is invalid")


@dataclass(frozen=True)
class ImportReceipt:
    external_id: str
    version: str
    bytes_written: int
    sha256: str

    def verify(self, staged_path: Path) -> None:
        if self.bytes_written < 0 or not _SHA256.fullmatch(self.sha256):
            raise ValueError("connector returned invalid import integrity evidence")
        if not staged_path.is_file() or staged_path.stat().st_size != self.bytes_written:
            raise ValueError("staged external media size does not match its receipt")
        digest = hashlib.sha256()
        with staged_path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != self.sha256:
            raise ValueError("staged external media hash does not match its receipt")


@dataclass(frozen=True)
class DeliveryRequest:
    external_parent_id: str
    name: str
    mime_type: str
    source_sha256: str
    source_size_bytes: int
    idempotency_key: str
    metadata: dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        if not _IDENTIFIER.fullmatch(self.external_parent_id):
            raise ValueError("external delivery parent ID is unsafe")
        if not self.name.strip() or len(self.name) > 400:
            raise ValueError("delivery name must contain 1-400 characters")
        if not self.mime_type or len(self.mime_type) > 200:
            raise ValueError("delivery MIME type is invalid")
        if not _SHA256.fullmatch(self.source_sha256):
            raise ValueError("delivery SHA-256 must be lowercase hexadecimal")
        if self.source_size_bytes < 0:
            raise ValueError("delivery source size cannot be negative")
        if not _IDENTIFIER.fullmatch(self.idempotency_key):
            raise ValueError("delivery idempotency key is unsafe")
        if len(self.metadata) > _MAX_METADATA:
            raise ValueError("delivery metadata is limited to 100 fields")


@dataclass(frozen=True)
class DeliveryReceipt:
    external_id: str
    version: str
    delivered_sha256: str
    delivered_size_bytes: int
    provider_request_id: str | None = None

    def validate(self, request: DeliveryRequest) -> None:
        if not _IDENTIFIER.fullmatch(self.external_id) or not _IDENTIFIER.fullmatch(
            self.version
        ):
            raise ValueError("delivery receipt has invalid external identity")
        if (
            self.delivered_sha256 != request.source_sha256
            or self.delivered_size_bytes != request.source_size_bytes
        ):
            raise ValueError("external delivery integrity does not match the source")
        if self.provider_request_id is not None and len(self.provider_request_id) > 500:
            raise ValueError("provider request ID is too long")


@runtime_checkable
class MediaConnector(Protocol):
    """Adapters stage bytes only; Studio owns policy, persistence, and audit."""

    id: str
    display_name: str
    capabilities: frozenset[ConnectorCapability]
    data_locations: tuple[str, ...]

    def status(self, secrets: dict[str, str | None]) -> ConnectorStatus: ...

    async def list_media(
        self,
        *,
        parent_id: str,
        cursor: str | None,
        limit: int,
        query: str | None,
        secrets: dict[str, str | None],
    ) -> ExternalMediaPage: ...

    async def stage_import(
        self,
        item: ExternalMediaItem,
        *,
        destination: Path,
        secrets: dict[str, str | None],
    ) -> ImportReceipt: ...

    async def deliver(
        self,
        source: Path,
        request: DeliveryRequest,
        *,
        secrets: dict[str, str | None],
    ) -> DeliveryReceipt: ...


def validate_connector(connector: MediaConnector) -> None:
    if not _IDENTIFIER.fullmatch(connector.id):
        raise ValueError("connector ID is unsafe")
    if not connector.display_name.strip() or len(connector.display_name) > 200:
        raise ValueError("connector display name is invalid")
    if not connector.capabilities:
        raise ValueError("connector must declare at least one capability")
    if not connector.capabilities.issubset(set(ConnectorCapability)):
        raise ValueError("connector declares an unknown capability")
    if len(connector.data_locations) > 100 or any(
        not value or len(value) > 100 for value in connector.data_locations
    ):
        raise ValueError("connector data locations are invalid")

