import asyncio
import sqlite3
import tempfile
from pathlib import Path

import pytest

from tg_request_bot.storage.requests import (
    IdempotencyConflict,
    RequestRepository,
)


@pytest.mark.asyncio
async def test_repository_closes_connections_before_temporary_directory_cleanup(
    tmp_path: Path,
) -> None:
    with tempfile.TemporaryDirectory(dir=tmp_path) as temp_dir:
        repository = RequestRepository(Path(temp_dir) / "requests.sqlite3")
        repository.initialize()
        await asyncio.to_thread(
            repository.enqueue,
            "request-1",
            {"name": "Клиент"},
        )

        queued = await asyncio.to_thread(repository.get, "request-1")

        assert queued is not None
        assert queued.status == "pending"

    assert not Path(temp_dir).exists()


def test_request_queue_is_idempotent_and_rejects_reused_ids(
    tmp_path: Path,
) -> None:
    repository = RequestRepository(tmp_path / "requests.sqlite3")
    repository.initialize()
    payload = {"name": "Анна", "created_at": "2026-12-05T10:00:00+00:00"}

    repository.enqueue("request-1", payload)
    repository.enqueue("request-1", payload)

    queued = repository.get("request-1")
    assert queued is not None
    assert queued.status == "pending"
    assert queued.payload == payload
    assert len(repository.list_pending()) == 1

    with pytest.raises(IdempotencyConflict):
        repository.enqueue("request-1", {"name": "Другое имя"})


def test_request_queue_marks_completed_requests_as_not_pending(
    tmp_path: Path,
) -> None:
    repository = RequestRepository(tmp_path / "requests.sqlite3")
    repository.initialize()
    repository.enqueue("request-2", {"name": "Клиент"})

    repository.mark_completed("request-2", [])

    queued = repository.get("request-2")
    assert queued is not None
    assert queued.status == "completed"
    assert queued.payload["attachment_links"] == []
    assert repository.list_pending() == []
    assert len(repository.list_notifications_pending()) == 1

    repository.mark_owner_notified("request-2")
    queued = repository.get("request-2")
    assert queued is not None
    assert queued.owner_notified_at is not None
    assert queued.payload == {}
    assert repository.list_notifications_pending() == []

    repository.enqueue("request-2", {"name": "Клиент"})


def test_pending_request_lookup_blocks_duplicate_user_submissions(
    tmp_path: Path,
) -> None:
    repository = RequestRepository(tmp_path / "requests.sqlite3")
    repository.initialize()
    repository.enqueue(
        "request-1",
        {"name": "Клиент", "telegram_id": 42},
    )
    repository.schedule_retry("request-1", "TemporaryError")

    assert repository.list_pending() == []
    assert repository.has_pending_for_user(42) is True
    assert repository.has_pending_for_user(99) is False

    repository.mark_completed("request-1", [])
    assert repository.has_pending_for_user(42) is False


def test_repository_migrates_existing_stage5_queue(tmp_path: Path) -> None:
    database_path = tmp_path / "requests.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE requests (
                request_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at TEXT NOT NULL,
                last_error_code TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO requests (
                request_id, payload_json, payload_hash, status,
                next_attempt_at, completed_at, created_at
            ) VALUES ('old-request', '{}', 'hash', 'completed',
                '2026-12-05T10:00:00+00:00',
                '2026-12-05T10:00:00+00:00',
                '2026-12-05T10:00:00+00:00')
            """
        )

    repository = RequestRepository(database_path)
    repository.initialize()

    migrated = repository.get("old-request")
    assert migrated is not None
    assert migrated.status == "completed"
    assert migrated.owner_notified_at == "2026-12-05T10:00:00+00:00"
    assert repository.list_notifications_pending() == []
