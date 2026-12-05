import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

RequestStatus = Literal["pending", "completed", "failed"]


class RequestStoreError(RuntimeError):
    """Raised when the local request queue cannot be used safely."""


class IdempotencyConflict(RequestStoreError):
    """Raised when a request ID is reused for different request data."""


@dataclass(frozen=True, slots=True)
class QueuedRequest:
    request_id: str
    payload: dict[str, object]
    status: RequestStatus
    attempts: int


class RequestRepository:
    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path

    def initialize(self) -> None:
        self._database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL
                        CHECK (status IN ('pending', 'completed', 'failed')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT NOT NULL,
                    last_error_code TEXT,
                    completed_at TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )

    def enqueue(self, request_id: str, payload: dict[str, object]) -> None:
        try:
            serialized = json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError) as error:
            raise RequestStoreError("Request data cannot be serialized.") from error

        payload_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        now = _utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload_hash FROM requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if existing is not None:
                if existing["payload_hash"] != payload_hash:
                    raise IdempotencyConflict(
                        "A request ID cannot be reused for different request data."
                    )
                return
            connection.execute(
                """
                INSERT INTO requests (
                    request_id, payload_json, payload_hash, status,
                    next_attempt_at, created_at
                ) VALUES (?, ?, ?, 'pending', ?, ?)
                """,
                (request_id, serialized, payload_hash, now, now),
            )

    def get(self, request_id: str) -> QueuedRequest | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT request_id, payload_json, status, attempts
                FROM requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
        return _queued_request(row) if row is not None else None

    def list_pending(self, *, limit: int = 50) -> list[QueuedRequest]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT request_id, payload_json, status, attempts
                FROM requests
                WHERE status = 'pending' AND next_attempt_at <= ?
                ORDER BY created_at
                LIMIT ?
                """,
                (_utc_now(), limit),
            ).fetchall()
        return [_queued_request(row) for row in rows]

    def mark_completed(self, request_id: str) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                UPDATE requests
                SET status = 'completed', payload_json = '{}',
                    completed_at = ?, last_error_code = NULL
                WHERE request_id = ? AND status = 'pending'
                """,
                (_utc_now(), request_id),
            )
            if result.rowcount == 0:
                row = connection.execute(
                    "SELECT status FROM requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if row is None or row["status"] != "completed":
                    raise RequestStoreError(
                        "The pending request could not be marked completed."
                    )

    def schedule_retry(self, request_id: str, error_code: str) -> None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT attempts FROM requests WHERE request_id = ? "
                "AND status = 'pending'",
                (request_id,),
            ).fetchone()
            if row is None:
                raise RequestStoreError("The pending request no longer exists.")
            attempts = int(row["attempts"])
            delay_seconds = min(3600, 30 * (2 ** min(attempts, 7)))
            next_attempt = (
                datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
            ).isoformat(timespec="microseconds")
            safe_error_code = "".join(
                character
                for character in error_code
                if character.isalnum() or character == "_"
            )[:80] or "UnknownError"
            connection.execute(
                """
                UPDATE requests
                SET attempts = attempts + 1,
                    next_attempt_at = ?,
                    last_error_code = ?
                WHERE request_id = ? AND status = 'pending'
                """,
                (next_attempt, safe_error_code, request_id),
            )

    def mark_failed(self, request_id: str, error_code: str) -> None:
        safe_error_code = "".join(
            character
            for character in error_code
            if character.isalnum() or character == "_"
        )[:80] or "InvalidRequest"
        with self._connect() as connection:
            result = connection.execute(
                """
                UPDATE requests
                SET status = 'failed', payload_json = '{}', last_error_code = ?
                WHERE request_id = ? AND status = 'pending'
                """,
                (safe_error_code, request_id),
            )
            if result.rowcount == 0:
                raise RequestStoreError(
                    "The pending request could not be marked failed."
                )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection


def _queued_request(row: sqlite3.Row) -> QueuedRequest:
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, json.JSONDecodeError) as error:
        raise RequestStoreError(
            "The local request queue contains invalid JSON."
        ) from error
    status = row["status"]
    if not isinstance(payload, dict) or status not in {
        "pending",
        "completed",
        "failed",
    }:
        raise RequestStoreError("The local request queue contains invalid data.")
    return QueuedRequest(
        request_id=row["request_id"],
        payload=payload,
        status=status,
        attempts=row["attempts"],
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
