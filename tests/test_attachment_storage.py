import os
import time
from pathlib import Path

import pytest

from tg_request_bot.services.attachments import AttachmentMetadata
from tg_request_bot.storage.attachments import (
    AttachmentStorageError,
    AttachmentStorageFull,
    LocalAttachmentStore,
)


def _attachment(
    *,
    file_name: str = "brief.txt",
    unique_id: str = "unique-file",
    size: int = 4,
) -> AttachmentMetadata:
    return {
        "file_id": "telegram-file",
        "file_unique_id": unique_id,
        "file_name": file_name,
        "file_size": size,
        "mime_type": "text/plain",
        "kind": "document",
    }


def test_local_attachment_store_is_idempotent(tmp_path: Path) -> None:
    store = LocalAttachmentStore(
        tmp_path / "attachments",
        max_storage_bytes=100,
        retention_days=30,
    )
    attachment = _attachment()

    first = store.save("request-1", attachment, b"data")
    repeated = store.save("request-1", attachment, b"data")

    assert first == repeated
    assert first.read_bytes() == b"data"
    assert store._used_bytes() == 4


def test_local_attachment_store_rejects_content_conflict(
    tmp_path: Path,
) -> None:
    store = LocalAttachmentStore(
        tmp_path / "attachments",
        max_storage_bytes=100,
        retention_days=30,
    )
    attachment = _attachment()
    store.save("request-1", attachment, b"data")

    with pytest.raises(AttachmentStorageError, match="different file"):
        store.save("request-1", attachment, b"evil")


def test_storage_limit_refuses_new_file_without_partial_write(
    tmp_path: Path,
) -> None:
    root = tmp_path / "attachments"
    store = LocalAttachmentStore(
        root,
        max_storage_bytes=3,
        retention_days=30,
    )

    with pytest.raises(AttachmentStorageFull):
        store.save("request-1", _attachment(), b"data")

    assert list(root.rglob("*")) == []


def test_retention_removes_only_expired_delivered_request_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "attachments"
    store = LocalAttachmentStore(
        root,
        max_storage_bytes=100,
        retention_days=30,
    )
    pending = store.save(
        "pending",
        _attachment(unique_id="pending-file"),
        b"data",
    )
    expired = store.save("expired", _attachment(), b"data")
    store.mark_delivered("expired")
    old_time = time.time() - 31 * 24 * 60 * 60
    os.utime(expired.parent / ".delivered", (old_time, old_time))

    assert store.cleanup_expired() == 1
    assert not expired.exists()
    assert pending.exists()


def test_mark_delivered_does_not_restart_retention_period(
    tmp_path: Path,
) -> None:
    store = LocalAttachmentStore(
        tmp_path / "attachments",
        max_storage_bytes=100,
        retention_days=30,
    )
    stored_path = store.save("request-1", _attachment(), b"data")
    marker = stored_path.parent / ".delivered"
    store.mark_delivered("request-1")
    original_mtime = marker.stat().st_mtime

    time.sleep(0.01)
    store.mark_delivered("request-1")

    assert marker.stat().st_mtime == original_mtime


def test_local_store_rejects_request_path_traversal(tmp_path: Path) -> None:
    store = LocalAttachmentStore(
        tmp_path / "attachments",
        max_storage_bytes=100,
        retention_days=30,
    )

    with pytest.raises(AttachmentStorageError, match="Request ID"):
        store.path_for("../outside", _attachment())
