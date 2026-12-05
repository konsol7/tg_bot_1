from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from tg_request_bot.services.attachments import (
    AttachmentValidationError,
    validate_file_content,
)


@pytest.mark.parametrize(
    ("file_name", "content"),
    [
        ("photo.jpg", b"\xff\xd8\xff" + b"image"),
        ("photo.png", b"\x89PNG\r\n\x1a\n" + b"image"),
        ("photo.webp", b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP"),
        ("brief.pdf", b"%PDF-1.7\n"),
        ("notes.txt", "Привет\n".encode("utf-8")),
        ("data.csv", "name,value\nАнна,1\n".encode("utf-8")),
    ],
)
def test_file_content_accepts_matching_signatures(
    file_name: str,
    content: bytes,
) -> None:
    validate_file_content(file_name, content)


@pytest.mark.parametrize(
    ("file_name", "content"),
    [
        ("brief.pdf", b"not a PDF"),
        ("photo.jpg", b"%PDF-1.7"),
        ("table.xlsx", b"PK but not a zip archive"),
        ("notes.txt", b"binary\x00content"),
    ],
)
def test_file_content_rejects_mismatched_signatures(
    file_name: str,
    content: bytes,
) -> None:
    with pytest.raises(AttachmentValidationError, match="не соответствует"):
        validate_file_content(file_name, content)


def test_file_content_checks_office_archive_members() -> None:
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")

    validate_file_content("brief.docx", buffer.getvalue())
