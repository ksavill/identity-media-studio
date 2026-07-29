import hashlib
from pathlib import Path

import pytest

from studio.integrations.media import (
    ConnectorCapability,
    DeliveryReceipt,
    DeliveryRequest,
    ExternalMediaItem,
    ExternalMediaPage,
    ImportReceipt,
    validate_connector,
)


class _Connector:
    id = "example-dam"
    display_name = "Example DAM"
    capabilities = frozenset(
        {ConnectorCapability.DISCOVER, ConnectorCapability.INGEST}
    )
    data_locations = ("us",)


def test_connector_items_pages_and_registry_metadata_are_bounded():
    validate_connector(_Connector())
    item = ExternalMediaItem(
        external_id="asset:123",
        version="etag:456",
        name="Interview.wav",
        kind="audio",
        size_bytes=3,
        sha256=hashlib.sha256(b"abc").hexdigest(),
        metadata={"collection": "Interviews"},
    )
    ExternalMediaPage(items=(item,), next_cursor="opaque-cursor").validate(
        requested_limit=10
    )
    with pytest.raises(ValueError, match="metadata"):
        ExternalMediaItem(
            external_id="asset:123",
            version="1",
            name="Bad.wav",
            kind="audio",
            metadata={"_secret": "must not cross the contract"},
        ).validate()


def test_import_and_delivery_receipts_fail_closed_on_integrity_drift(tmp_path: Path):
    staged = tmp_path / "staged.bin"
    staged.write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    ImportReceipt(
        external_id="asset:123",
        version="1",
        bytes_written=3,
        sha256=digest,
    ).verify(staged)
    with pytest.raises(ValueError, match="hash"):
        ImportReceipt(
            external_id="asset:123",
            version="1",
            bytes_written=3,
            sha256="0" * 64,
        ).verify(staged)

    request = DeliveryRequest(
        external_parent_id="folder:456",
        name="Delivery.mp4",
        mime_type="video/mp4",
        source_sha256=digest,
        source_size_bytes=3,
        idempotency_key="delivery-123",
    )
    request.validate()
    DeliveryReceipt(
        external_id="asset:789",
        version="etag:abc",
        delivered_sha256=digest,
        delivered_size_bytes=3,
    ).validate(request)
    with pytest.raises(ValueError, match="integrity"):
        DeliveryReceipt(
            external_id="asset:789",
            version="etag:def",
            delivered_sha256="f" * 64,
            delivered_size_bytes=3,
        ).validate(request)

