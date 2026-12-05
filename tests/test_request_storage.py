from pathlib import Path

import pytest

from tg_request_bot.storage.requests import (
    IdempotencyConflict,
    RequestRepository,
)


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

    repository.mark_completed("request-2")

    queued = repository.get("request-2")
    assert queued is not None
    assert queued.status == "completed"
    assert queued.payload == {}
    assert repository.list_pending() == []

    repository.enqueue("request-2", {"name": "Клиент"})
