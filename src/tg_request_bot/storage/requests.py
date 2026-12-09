import hashlib
import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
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
    notification_attempts: int
    owner_notified_at: str | None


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
                    created_at TEXT NOT NULL,
                    notification_attempts INTEGER NOT NULL DEFAULT 0,
                    next_notification_at TEXT,
                    owner_notified_at TEXT,
                    last_notification_error_code TEXT
                )
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(requests)")
            }
            if "notification_attempts" not in columns:
                connection.execute(
                    "ALTER TABLE requests ADD COLUMN notification_attempts "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            if "next_notification_at" not in columns:
                connection.execute(
                    "ALTER TABLE requests ADD COLUMN next_notification_at TEXT"
                )
            if "owner_notified_at" not in columns:
                connection.execute(
                    "ALTER TABLE requests ADD COLUMN owner_notified_at TEXT"
                )
            if "last_notification_error_code" not in columns:
                connection.execute(
                    "ALTER TABLE requests ADD COLUMN last_notification_error_code TEXT"
                )
            connection.execute(
                """
                UPDATE requests
                SET owner_notified_at = completed_at
                WHERE status = 'completed'
                    AND payload_json = '{}'
                    AND owner_notified_at IS NULL
                """
            )
            connection.execute(
                """
                UPDATE requests
                SET next_notification_at = COALESCE(
                    next_notification_at,
                    completed_at,
                    created_at
                )
                WHERE status = 'completed' AND owner_notified_at IS NULL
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
                SELECT request_id, payload_json, status, attempts,
                    notification_attempts, owner_notified_at
                FROM requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
        return _queued_request(row) if row is not None else None

    def list_pending(self, *, limit: int = 50) -> list[QueuedRequest]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT request_id, payload_json, status, attempts,
                    notification_attempts, owner_notified_at
                FROM requests
                WHERE status = 'pending' AND next_attempt_at <= ?
                ORDER BY created_at
                LIMIT ?
                """,
                (_utc_now(), limit),
            ).fetchall()
        return [_queued_request(row) for row in rows]

    def has_pending_for_user(self, telegram_id: int) -> bool:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT request_id, payload_json, status, attempts,
                    notification_attempts, owner_notified_at
                FROM requests
                WHERE status = 'pending'
                """
            ).fetchall()
        return any(
            _queued_request(row).payload.get("telegram_id") == telegram_id
            for row in rows
        )

    def list_notifications_pending(self, *, limit: int = 50) -> list[QueuedRequest]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT request_id, payload_json, status, attempts,
                    notification_attempts, owner_notified_at
                FROM requests
                WHERE status = 'completed'
                    AND owner_notified_at IS NULL
                    AND next_notification_at <= ?
                ORDER BY completed_at
                LIMIT ?
                """,
                (_utc_now(), limit),
            ).fetchall()
        return [_queued_request(row) for row in rows]

    def mark_completed(
        self,
        request_id: str,
        attachment_links: list[str],
    ) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT payload_json, status FROM requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if row is None:
                raise RequestStoreError("The pending request no longer exists.")
            if row["status"] == "completed":
                return
            if row["status"] != "pending":
                raise RequestStoreError(
                    "Only a pending request can be marked completed."
                )
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, json.JSONDecodeError) as error:
                raise RequestStoreError(
                    "The local request queue contains invalid JSON."
                ) from error
            if not isinstance(payload, dict):
                raise RequestStoreError(
                    "The local request queue contains invalid data."
                )
            payload["attachment_links"] = attachment_links
            serialized = json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            now = _utc_now()
            connection.execute(
                """
                UPDATE requests
                SET status = 'completed', payload_json = ?,
                    completed_at = ?, last_error_code = NULL,
                    next_notification_at = ?
                WHERE request_id = ? AND status = 'pending'
                """,
                (serialized, now, now, request_id),
            )

    def mark_owner_notified(self, request_id: str) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                UPDATE requests
                SET owner_notified_at = ?, payload_json = '{}',
                    next_notification_at = NULL,
                    last_notification_error_code = NULL
                WHERE request_id = ? AND status = 'completed'
                    AND owner_notified_at IS NULL
                """,
                (_utc_now(), request_id),
            )
            if result.rowcount == 0:
                row = connection.execute(
                    "SELECT owner_notified_at FROM requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if row is None or row["owner_notified_at"] is None:
                    raise RequestStoreError(
                        "The owner notification could not be marked sent."
                    )

    def schedule_notification_retry(
        self,
        request_id: str,
        error_code: str,
    ) -> None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT notification_attempts FROM requests
                WHERE request_id = ? AND status = 'completed'
                    AND owner_notified_at IS NULL
                """,
                (request_id,),
            ).fetchone()
            if row is None:
                raise RequestStoreError(
                    "The pending owner notification no longer exists."
                )
            attempts = int(row["notification_attempts"])
            delay_seconds = min(3600, 30 * (2 ** min(attempts, 7)))
            next_attempt = (
                datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
            ).isoformat(timespec="microseconds")
            connection.execute(
                """
                UPDATE requests
                SET notification_attempts = notification_attempts + 1,
                    next_notification_at = ?,
                    last_notification_error_code = ?
                WHERE request_id = ? AND status = 'completed'
                    AND owner_notified_at IS NULL
                """,
                (
                    next_attempt,
                    _safe_error_code(error_code, "UnknownError"),
                    request_id,
                ),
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
            connection.execute(
                """
                UPDATE requests
                SET attempts = attempts + 1,
                    next_attempt_at = ?,
                    last_error_code = ?
                WHERE request_id = ? AND status = 'pending'
                """,
                (
                    next_attempt,
                    _safe_error_code(error_code, "UnknownError"),
                    request_id,
                ),
            )

    def mark_failed(self, request_id: str, error_code: str) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                UPDATE requests
                SET status = 'failed', payload_json = '{}', last_error_code = ?
                WHERE request_id = ? AND status = 'pending'
                """,
                (_safe_error_code(error_code, "InvalidRequest"), request_id),
            )
            if result.rowcount == 0:
                row = connection.execute(
                    "SELECT status FROM requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if row is None or row["status"] != "failed":
                    raise RequestStoreError(
                        "The pending request could not be marked failed."
                    )

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self._database_path, timeout=30)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=30000")
            with connection:
                yield connection
        finally:
            connection.close()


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
        notification_attempts=row["notification_attempts"],
        owner_notified_at=row["owner_notified_at"],
    )


def _safe_error_code(value: str, fallback: str) -> str:
    return "".join(
        character for character in value if character.isalnum() or character == "_"
    )[:80] or fallback


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
