from collections.abc import Callable
from typing import Any

import pytest

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.integrations.google_drive import GoogleDriveClient
from tg_request_bot.services.attachments import AttachmentMetadata


class FakeRequest:
    def __init__(self, callback: Callable[[], dict[str, Any]]) -> None:
        self._callback = callback

    def execute(self) -> dict[str, Any]:
        return self._callback()


class FakeDrive:
    def __init__(self) -> None:
        self.files_by_properties: dict[tuple[str, str], dict[str, str]] = {}
        self.created_files: list[dict[str, object]] = []
        self.metadata_by_id: dict[str, dict[str, object]] = {}
        self.updated_files: list[str] = []

    def files(self) -> "FakeDrive":
        return self

    def list(
        self,
        *,
        q: str,
        spaces: str,
        includeItemsFromAllDrives: bool,
        pageSize: int,
        fields: str,
        supportsAllDrives: bool,
    ) -> FakeRequest:
        assert spaces == "drive"
        assert includeItemsFromAllDrives is True
        assert pageSize == 3
        assert fields == "files(id,webViewLink)"
        assert supportsAllDrives is True

        def list_files() -> dict[str, Any]:
            if "key='application'" in q:
                marker = ("application", "tg_request_bot_folder")
            elif "mimeType=" in q:
                marker = ("request_id", "request-1")
            else:
                marker = ("attachment_id", "unique-1")
            value = self.files_by_properties.get(marker)
            return {"files": [value] if value else []}

        return FakeRequest(list_files)

    def create(
        self,
        *,
        body: dict[str, object],
        fields: str,
        media_body=None,
        supportsAllDrives: bool = False,
    ) -> FakeRequest:
        assert fields in {"id", "id,webViewLink"}
        assert supportsAllDrives is True

        def create_file() -> dict[str, Any]:
            file_id = f"file-{len(self.created_files) + 1}"
            properties = body["appProperties"]
            if "attachment_id" in properties:
                assert media_body is not None
                marker = ("attachment_id", properties["attachment_id"])
                result = {
                    "id": file_id,
                    "webViewLink": (
                        f"https://drive.google.com/file/d/{file_id}/view"
                    ),
                }
            elif "request_id" in properties:
                marker = ("request_id", properties["request_id"])
                result = {"id": file_id}
            else:
                marker = ("application", properties["application"])
                result = {"id": file_id}
            self.files_by_properties[marker] = result
            self.created_files.append(body)
            self.metadata_by_id[file_id] = {
                **body,
                **result,
                "trashed": False,
            }
            return result

        return FakeRequest(create_file)

    def get(
        self,
        *,
        fileId: str,
        fields: str,
        supportsAllDrives: bool,
    ) -> FakeRequest:
        assert fields == "id,name,parents,appProperties,trashed"
        assert supportsAllDrives is True
        return FakeRequest(lambda: self.metadata_by_id[fileId])

    def update(
        self,
        *,
        fileId: str,
        body: dict[str, object],
        fields: str,
        supportsAllDrives: bool,
    ) -> FakeRequest:
        assert body == {"trashed": True}
        assert fields == "id,trashed"
        assert supportsAllDrives is True

        def update_file() -> dict[str, Any]:
            self.updated_files.append(fileId)
            self.metadata_by_id[fileId]["trashed"] = True
            return {"id": fileId, "trashed": True}

        return FakeRequest(update_file)


def test_drive_reuses_request_folder_and_attachment() -> None:
    service = FakeDrive()
    client = GoogleDriveClient(service, "parent-folder")
    attachment: AttachmentMetadata = {
        "file_id": "telegram-file",
        "file_unique_id": "unique-1",
        "file_name": "brief.pdf",
        "file_size": 9,
        "mime_type": "application/pdf",
        "kind": "document",
    }

    folder_id = client.ensure_request_folder("request-1")
    assert folder_id == client.ensure_request_folder("request-1")
    first_link = client.upload_attachment(
        "request-1", folder_id, attachment, b"%PDF-1.7\n"
    )
    second_link = client.upload_attachment(
        "request-1", folder_id, attachment, b"%PDF-1.7\n"
    )

    assert first_link == second_link
    assert len(service.created_files) == 2
    assert service.created_files[0]["parents"] == ["parent-folder"]
    assert service.created_files[1]["parents"] == [folder_id]


def test_drive_creates_and_reuses_private_application_folder() -> None:
    service = FakeDrive()
    client = GoogleDriveClient(service)

    folder_id = client.ensure_request_folder("request-1")
    assert service.created_files[0]["parents"] == ["root"]
    assert folder_id == client.ensure_request_folder("request-1")
    assert len(service.created_files) == 2


def test_drive_trashes_only_attachment_owned_by_the_request() -> None:
    service = FakeDrive()
    client = GoogleDriveClient(service, "parent-folder")
    folder_id = client.ensure_request_folder("request-1")
    attachment: AttachmentMetadata = {
        "file_id": "telegram-file",
        "file_unique_id": "unique-1",
        "file_name": "brief.pdf",
        "file_size": 9,
        "mime_type": "application/pdf",
        "kind": "document",
    }
    link = client.upload_attachment(
        "request-1",
        folder_id,
        attachment,
        b"%PDF-1.7\n",
    )

    assert client.trash_request_attachment("request-1", link) == "brief.pdf"
    assert service.updated_files == ["file-2"]

    with pytest.raises(GoogleIntegrationError, match="does not belong"):
        client.trash_request_attachment("request-2", link)
    assert service.updated_files == ["file-2"]


def test_drive_rejects_non_drive_attachment_links() -> None:
    client = GoogleDriveClient(FakeDrive(), "parent-folder")

    with pytest.raises(GoogleIntegrationError, match="trusted Google Drive"):
        client.trash_request_attachment(
            "request-1",
            "https://example.com/file/d/foreign/view",
        )
