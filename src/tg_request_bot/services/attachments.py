import ntpath
import re
import unicodedata
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from typing import Literal, TypedDict

from aiogram.types import Message

DEFAULT_MAX_FILES = 5
DEFAULT_MAX_FILE_SIZE_MB = 20
_DOCUMENT_MIME_TYPES: dict[str, tuple[str, ...]] = {
    ".csv": ("text/csv", "application/vnd.ms-excel"),
    ".doc": ("application/msword",),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    ".jpeg": ("image/jpeg",),
    ".jpg": ("image/jpeg", "image/jpg"),
    ".odt": ("application/vnd.oasis.opendocument.text",),
    ".ods": ("application/vnd.oasis.opendocument.spreadsheet",),
    ".pdf": ("application/pdf",),
    ".png": ("image/png",),
    ".ppt": ("application/vnd.ms-powerpoint",),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ),
    ".rtf": ("application/rtf", "text/rtf"),
    ".txt": ("text/plain",),
    ".webp": ("image/webp",),
    ".xls": ("application/vnd.ms-excel",),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
}


class AttachmentMetadata(TypedDict):
    file_id: str
    file_unique_id: str
    file_name: str
    file_size: int
    mime_type: str
    kind: Literal["photo", "document"]


class AttachmentValidationError(ValueError):
    """Raised when an incoming Telegram file is not acceptable."""


def validate_attachment(
    message: Message,
    *,
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
) -> AttachmentMetadata:
    max_size = max_file_size_mb * 1024 * 1024

    if message.photo:
        photo = message.photo[-1]
        if photo.file_size is None:
            raise AttachmentValidationError(
                "Не удалось определить размер фотографии. Отправьте её ещё раз."
            )
        _validate_size(photo.file_size, max_size)
        return {
            "file_id": photo.file_id,
            "file_unique_id": photo.file_unique_id,
            "file_name": f"photo-{photo.file_unique_id}.jpg",
            "file_size": photo.file_size,
            "mime_type": "image/jpeg",
            "kind": "photo",
        }

    document = message.document
    if document is None:
        raise AttachmentValidationError(
            "Можно прикрепить фотографию или поддерживаемый документ."
        )
    if document.file_size is None:
        raise AttachmentValidationError(
            "Не удалось определить размер файла. Отправьте его ещё раз."
        )
    _validate_size(document.file_size, max_size)
    if not document.file_name:
        raise AttachmentValidationError(
            "У документа должно быть имя с поддерживаемым расширением."
        )

    file_name = _safe_file_name(document.file_name)
    extension = PurePosixPath(file_name).suffix.lower()
    allowed_mime_types = _DOCUMENT_MIME_TYPES.get(extension)
    if allowed_mime_types is None:
        raise AttachmentValidationError(
            "Этот тип файла не поддерживается. Разрешены изображения, "
            "PDF и распространённые офисные документы."
        )

    mime_type = (document.mime_type or "").lower()
    if mime_type and mime_type != "application/octet-stream":
        if mime_type not in allowed_mime_types:
            raise AttachmentValidationError(
                "Тип файла не соответствует его расширению."
            )
    else:
        mime_type = next(iter(allowed_mime_types))

    return {
        "file_id": document.file_id,
        "file_unique_id": document.file_unique_id,
        "file_name": file_name,
        "file_size": document.file_size,
        "mime_type": mime_type,
        "kind": "document",
    }


def append_attachment(
    attachments: list[AttachmentMetadata],
    attachment: AttachmentMetadata,
    *,
    max_files: int = DEFAULT_MAX_FILES,
) -> list[AttachmentMetadata]:
    if any(
        item["file_unique_id"] == attachment["file_unique_id"]
        for item in attachments
    ):
        raise AttachmentValidationError("Этот файл уже прикреплён.")
    if len(attachments) >= max_files:
        raise AttachmentValidationError(
            f"Достигнут лимит: {max_files} {_file_word(max_files)}."
        )
    return [*attachments, attachment]


def validate_file_content(file_name: str, content: bytes) -> None:
    if not content:
        raise AttachmentValidationError("Файл пустой.")

    extension = PurePosixPath(file_name).suffix.lower()
    valid = False
    if extension in {".jpg", ".jpeg"}:
        valid = content.startswith(b"\xff\xd8\xff")
    elif extension == ".png":
        valid = content.startswith(b"\x89PNG\r\n\x1a\n")
    elif extension == ".webp":
        valid = (
            len(content) >= 12
            and content.startswith(b"RIFF")
            and content[8:12] == b"WEBP"
        )
    elif extension == ".pdf":
        valid = content.startswith(b"%PDF-")
    elif extension == ".rtf":
        valid = content.lstrip().startswith(b"{\\rtf")
    elif extension in {".doc", ".xls", ".ppt"}:
        valid = content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    elif extension in {".docx", ".xlsx", ".pptx"}:
        valid = _valid_office_archive(extension, content)
    elif extension in {".odt", ".ods"}:
        valid = _valid_open_document_archive(extension, content)
    elif extension in {".csv", ".txt"}:
        valid = _valid_text_content(content)

    if not valid:
        raise AttachmentValidationError(
            "Содержимое файла не соответствует его расширению. "
            "Удалите файл и отправьте корректный документ."
        )


def _validate_size(file_size: int, max_size: int) -> None:
    if file_size <= 0:
        raise AttachmentValidationError("Размер файла должен быть больше нуля.")
    if file_size > max_size:
        limit_mb = max_size // (1024 * 1024)
        raise AttachmentValidationError(
            f"Файл превышает лимит {limit_mb} МБ."
        )


def _safe_file_name(value: str) -> str:
    basename = PurePosixPath(ntpath.basename(value)).name
    normalized = unicodedata.normalize("NFKC", basename)
    cleaned = "".join(
        character
        for character in normalized
        if character.isprintable() and character not in {"/", "\\", "\x00"}
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        raise AttachmentValidationError("Не удалось распознать имя файла.")
    if len(cleaned) > 128:
        stem, extension = PurePosixPath(cleaned).stem, PurePosixPath(cleaned).suffix
        if len(extension) >= 128:
            cleaned = cleaned[:128]
        else:
            cleaned = f"{stem[: 128 - len(extension)]}{extension}"
    return cleaned


def _valid_office_archive(extension: str, content: bytes) -> bool:
    required_members = {
        ".docx": {"[Content_Types].xml", "word/document.xml"},
        ".xlsx": {"[Content_Types].xml", "xl/workbook.xml"},
        ".pptx": {"[Content_Types].xml", "ppt/presentation.xml"},
    }[extension]
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            members = archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False
    return len(members) <= 10000 and required_members.issubset(members)


def _valid_open_document_archive(extension: str, content: bytes) -> bool:
    expected_mimetype = {
        ".odt": b"application/vnd.oasis.opendocument.text",
        ".ods": b"application/vnd.oasis.opendocument.spreadsheet",
    }[extension]
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            mimetype = archive.getinfo("mimetype")
            if mimetype.file_size > 128:
                return False
            return (
                "META-INF/manifest.xml" in archive.namelist()
                and archive.read("mimetype") == expected_mimetype
            )
    except (KeyError, OSError, zipfile.BadZipFile):
        return False


def _valid_text_content(content: bytes) -> bool:
    if b"\x00" in content:
        return False
    return all(
        character >= 32 or character in {9, 10, 13}
        for character in content
    )


def _file_word(count: int) -> str:
    last_two = count % 100
    last_digit = count % 10
    if 11 <= last_two <= 14:
        return "файлов"
    if last_digit == 1:
        return "файл"
    if 2 <= last_digit <= 4:
        return "файла"
    return "файлов"
