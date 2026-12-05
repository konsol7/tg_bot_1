import hashlib
import os
import re
import shutil
import stat
import time
from pathlib import Path
from uuid import uuid4

from tg_request_bot.services.attachments import AttachmentMetadata


class AttachmentStorageError(RuntimeError):
    """Raised when an attachment cannot be stored or retrieved safely."""


class AttachmentStorageFull(AttachmentStorageError):
    """Raised when the configured attachment storage limit would be exceeded."""


class LocalAttachmentStore:
    def __init__(
        self,
        root: Path,
        *,
        max_storage_bytes: int,
        retention_days: int,
    ) -> None:
        if max_storage_bytes <= 0 or retention_days <= 0:
            raise ValueError("Attachment storage limits must be positive.")
        self._root = root
        self._max_storage_bytes = max_storage_bytes
        self._retention_seconds = retention_days * 24 * 60 * 60

    def existing_path(
        self,
        request_id: str,
        attachment: AttachmentMetadata,
    ) -> Path | None:
        self._ensure_root()
        path = self._path(request_id, attachment)
        if path.is_symlink():
            raise AttachmentStorageError("Stored attachment path is invalid.")
        if path.parent.is_symlink():
            raise AttachmentStorageError("Stored attachment path is invalid.")
        if not path.exists():
            return None
        if not path.is_file():
            raise AttachmentStorageError("Stored attachment is not a regular file.")
        if path.stat().st_size != attachment["file_size"]:
            raise AttachmentStorageError("Stored attachment size is inconsistent.")
        return path

    def save(
        self,
        request_id: str,
        attachment: AttachmentMetadata,
        content: bytes,
    ) -> Path:
        self._ensure_root()
        self.cleanup_expired()
        path = self._path(request_id, attachment)
        existing = self.existing_path(request_id, attachment)
        if existing is not None:
            try:
                existing_content = existing.read_bytes()
            except OSError as error:
                raise AttachmentStorageError(
                    "Could not read the existing stored attachment."
                ) from error
            if _sha256(existing_content) != _sha256(content):
                raise AttachmentStorageError(
                    "A different file already exists for this attachment."
                )
            return existing

        used_bytes = self._used_bytes()
        if used_bytes + len(content) > self._max_storage_bytes:
            raise AttachmentStorageFull(
                "The configured attachment storage limit has been reached."
            )

        request_dir = path.parent
        request_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if request_dir.is_symlink():
            raise AttachmentStorageError("Attachment request directory is invalid.")

        temporary_path = request_dir / f".{path.name}.{uuid4().hex}.tmp"
        try:
            with temporary_path.open("xb") as temporary_file:
                temporary_file.write(content)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, path)
        except OSError as error:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                raise AttachmentStorageError(
                    "Could not write or clean up a temporary attachment file."
                ) from cleanup_error
            raise AttachmentStorageError(
                "Could not write an attachment to local storage."
            ) from error
        return path

    def path_for(
        self,
        request_id: str,
        attachment: AttachmentMetadata,
    ) -> Path:
        path = self.existing_path(request_id, attachment)
        if path is None:
            raise AttachmentStorageError("A stored attachment is missing.")
        return path

    def mark_delivered(self, request_id: str) -> None:
        self._ensure_root()
        request_dir = self._request_dir(request_id)
        if request_dir.is_symlink() or not request_dir.is_dir():
            raise AttachmentStorageError("Attachment request directory is missing.")
        marker = request_dir / ".delivered"
        if marker.is_symlink():
            raise AttachmentStorageError("Attachment delivery marker is invalid.")
        if marker.exists():
            if not marker.is_file():
                raise AttachmentStorageError(
                    "Attachment delivery marker is invalid."
                )
            return
        temporary_path = request_dir / f".delivered.{uuid4().hex}.tmp"
        try:
            with temporary_path.open("xb") as temporary_file:
                temporary_file.write(b"delivered")
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, marker)
        except OSError as error:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                raise AttachmentStorageError(
                    "Could not record delivery or clean up its temporary marker."
                ) from cleanup_error
            raise AttachmentStorageError(
                "Could not record attachment delivery."
            ) from error

    def discard_request(self, request_id: str) -> None:
        self._ensure_root()
        request_dir = self._request_dir(request_id)
        if request_dir.is_symlink():
            raise AttachmentStorageError("Attachment request directory is invalid.")
        if not request_dir.exists():
            return
        if not request_dir.is_dir():
            raise AttachmentStorageError("Attachment request directory is invalid.")
        try:
            shutil.rmtree(request_dir)
        except OSError as error:
            raise AttachmentStorageError(
                "Could not remove attachments for a rejected request."
            ) from error

    def cleanup_expired(self) -> int:
        if not self._root.exists() and not self._root.is_symlink():
            return 0
        self._ensure_root()
        cutoff = time.time() - self._retention_seconds
        removed = 0
        try:
            for request_dir in self._root.iterdir():
                if request_dir.is_symlink() or not request_dir.is_dir():
                    continue
                marker = request_dir / ".delivered"
                if marker.is_symlink() or not marker.is_file():
                    continue
                if marker.stat().st_mtime >= cutoff:
                    continue
                shutil.rmtree(request_dir)
                removed += 1
        except OSError as error:
            raise AttachmentStorageError(
                "Could not remove expired delivered attachments."
            ) from error
        return removed

    def _ensure_root(self) -> None:
        try:
            self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self._root.is_symlink() or not self._root.is_dir():
                raise AttachmentStorageError(
                    "Attachment storage root is not a directory."
                )
        except OSError as error:
            raise AttachmentStorageError(
                "Could not access local attachment storage."
            ) from error

    def _request_dir(self, request_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", request_id):
            raise AttachmentStorageError("Request ID is invalid for local storage.")
        return self._root / request_id

    def _path(
        self,
        request_id: str,
        attachment: AttachmentMetadata,
    ) -> Path:
        unique_id_hash = hashlib.sha256(
            attachment["file_unique_id"].encode("utf-8")
        ).hexdigest()
        return self._request_dir(request_id) / f"{unique_id_hash}.blob"

    def _used_bytes(self) -> int:
        total = 0
        for current, directories, filenames in os.walk(
            self._root,
            followlinks=False,
            onerror=_raise_walk_error,
        ):
            current_path = Path(current)
            directories[:] = [
                name
                for name in directories
                if not (current_path / name).is_symlink()
            ]
            for filename in filenames:
                path = current_path / filename
                try:
                    file_stat = path.stat(follow_symlinks=False)
                except OSError as error:
                    raise AttachmentStorageError(
                        "Could not calculate attachment storage usage."
                    ) from error
                if stat.S_ISREG(file_stat.st_mode):
                    total += file_stat.st_size
        return total


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _raise_walk_error(error: OSError) -> None:
    raise error
