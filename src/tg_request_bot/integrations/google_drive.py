from io import BytesIO
from urllib.parse import parse_qs, urlparse

from googleapiclient.discovery import Resource
from googleapiclient.http import MediaIoBaseUpload

from tg_request_bot.services.attachments import AttachmentMetadata

from .errors import GoogleIntegrationError

_FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
_APPLICATION_FOLDER_PROPERTY = "tg_request_bot_folder"


class GoogleDriveClient:
    def __init__(
        self,
        service: Resource,
        parent_folder_id: str | None = None,
    ) -> None:
        self._service = service
        self._parent_folder_id = parent_folder_id

    def ensure_request_folder(self, request_id: str) -> str:
        parent_folder_id = (
            self._parent_folder_id or self._ensure_application_folder()
        )
        escaped_id = _escape_query_value(request_id)
        query = (
            f"'{_escape_query_value(parent_folder_id)}' in parents "
            f"and appProperties has {{ key='request_id' and value='{escaped_id}' }} "
            f"and mimeType='{_FOLDER_MIME_TYPE}' and trashed=false"
        )
        existing = self._list_files(query)
        if len(existing) > 1:
            raise GoogleIntegrationError(
                "More than one Drive folder exists for this request."
            )
        if existing:
            folder_id = existing[0].get("id")
            if not isinstance(folder_id, str) or not folder_id:
                raise GoogleIntegrationError(
                    "The existing Drive folder has no file ID."
                )
            return folder_id

        try:
            result = (
                self._service.files()
                .create(
                    body={
                        "name": f"Заявка {request_id}",
                        "mimeType": _FOLDER_MIME_TYPE,
                        "parents": [parent_folder_id],
                        "appProperties": {"request_id": request_id},
                    },
                    fields="id",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not create the request folder in Drive."
            ) from error

        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Drive returned an invalid folder response."
            )
        folder_id = result.get("id")
        if not isinstance(folder_id, str) or not folder_id:
            raise GoogleIntegrationError(
                "Google Drive did not return the created folder ID."
            )
        return folder_id

    def _ensure_application_folder(self) -> str:
        query = (
            f"'root' in parents and appProperties has "
            f"{{ key='application' and value='{_APPLICATION_FOLDER_PROPERTY}' }} "
            f"and mimeType='{_FOLDER_MIME_TYPE}' and trashed=false"
        )
        existing = self._list_files(query)
        if len(existing) > 1:
            raise GoogleIntegrationError(
                "More than one application folder exists in Drive."
            )
        if existing:
            folder_id = existing[0].get("id")
            if not isinstance(folder_id, str) or not folder_id:
                raise GoogleIntegrationError(
                    "The existing application folder has no file ID."
                )
            self._parent_folder_id = folder_id
            return folder_id

        try:
            result = (
                self._service.files()
                .create(
                    body={
                        "name": "Telegram request bot",
                        "mimeType": _FOLDER_MIME_TYPE,
                        "parents": ["root"],
                        "appProperties": {
                            "application": _APPLICATION_FOLDER_PROPERTY
                        },
                    },
                    fields="id",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not create the application folder in Drive."
            ) from error

        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Drive returned an invalid application folder response."
            )
        folder_id = result.get("id")
        if not isinstance(folder_id, str) or not folder_id:
            raise GoogleIntegrationError(
                "Google Drive did not return the application folder ID."
            )
        self._parent_folder_id = folder_id
        return folder_id

    def upload_attachment(
        self,
        request_id: str,
        folder_id: str,
        attachment: AttachmentMetadata,
        content: bytes,
    ) -> str:
        escaped_request_id = _escape_query_value(request_id)
        escaped_file_id = _escape_query_value(attachment["file_unique_id"])
        query = (
            f"'{_escape_query_value(folder_id)}' in parents and appProperties has "
            f"{{ key='request_id' and value='{escaped_request_id}' }} "
            "and appProperties has "
            f"{{ key='attachment_id' and value='{escaped_file_id}' }} "
            "and trashed=false"
        )
        existing = self._list_files(query)
        if len(existing) > 1:
            raise GoogleIntegrationError(
                "More than one Drive file exists for this attachment."
            )
        if existing:
            return _web_view_link(existing[0])

        upload = MediaIoBaseUpload(
            BytesIO(content),
            mimetype=attachment["mime_type"],
            resumable=False,
        )
        try:
            result = (
                self._service.files()
                .create(
                    body={
                        "name": attachment["file_name"],
                        "parents": [folder_id],
                        "appProperties": {
                            "request_id": request_id,
                            "attachment_id": attachment["file_unique_id"],
                        },
                    },
                    media_body=upload,
                    fields="id,webViewLink",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not upload an attachment to Drive."
            ) from error
        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Drive returned an invalid upload response."
            )
        return _web_view_link(result)

    def trash_request_attachment(self, request_id: str, link: str) -> str:
        file_id = _drive_file_id(link)
        folder_id = self.ensure_request_folder(request_id)
        try:
            file_data = (
                self._service.files()
                .get(
                    fileId=file_id,
                    fields="id,name,parents,appProperties,trashed",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not verify the attachment in Google Drive."
            ) from error
        if not isinstance(file_data, dict):
            raise GoogleIntegrationError(
                "Google Drive returned invalid attachment metadata."
            )
        parents = file_data.get("parents", [])
        properties = file_data.get("appProperties", {})
        if (
            file_data.get("id") != file_id
            or file_data.get("trashed") is True
            or not isinstance(parents, list)
            or folder_id not in parents
            or not isinstance(properties, dict)
            or properties.get("request_id") != request_id
            or not isinstance(properties.get("attachment_id"), str)
            or not properties.get("attachment_id")
        ):
            raise GoogleIntegrationError(
                "The attachment does not belong to this request."
            )
        name = file_data.get("name")
        if not isinstance(name, str) or not name:
            raise GoogleIntegrationError(
                "Google Drive returned an attachment without a name."
            )
        try:
            result = (
                self._service.files()
                .update(
                    fileId=file_id,
                    body={"trashed": True},
                    fields="id,trashed",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not move the attachment to the Google Drive trash."
            ) from error
        if not isinstance(result, dict) or result.get("trashed") is not True:
            raise GoogleIntegrationError(
                "Google Drive did not confirm moving the attachment to trash."
            )
        return name

    def _list_files(self, query: str) -> list[dict[str, object]]:
        try:
            result = (
                self._service.files()
                .list(
                    q=query,
                    spaces="drive",
                    includeItemsFromAllDrives=True,
                    pageSize=3,
                    fields="files(id,webViewLink)",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not search files in Google Drive."
            ) from error
        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Drive returned an invalid file list response."
            )
        files = result.get("files", [])
        if not isinstance(files, list):
            raise GoogleIntegrationError(
                "Google Drive returned an invalid file list."
            )
        if any(not isinstance(item, dict) for item in files):
            raise GoogleIntegrationError(
                "Google Drive returned an invalid file entry."
            )
        return files


def _web_view_link(file_data: dict[str, object]) -> str:
    link = file_data.get("webViewLink")
    if not isinstance(link, str) or not link:
        raise GoogleIntegrationError(
            "Google Drive did not return an attachment link."
        )
    return link


def _escape_query_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _drive_file_id(link: str) -> str:
    parsed = urlparse(link)
    if parsed.scheme != "https" or parsed.hostname not in {
        "drive.google.com",
        "docs.google.com",
    }:
        raise GoogleIntegrationError(
            "The attachment link is not a trusted Google Drive link."
        )
    query_id = parse_qs(parsed.query).get("id", [])
    if query_id and query_id[0]:
        return query_id[0]
    parts = parsed.path.split("/")
    if "d" in parts:
        index = parts.index("d")
        if index + 1 < len(parts) and parts[index + 1]:
            return parts[index + 1]
    raise GoogleIntegrationError(
        "The Google Drive attachment link does not contain a file ID."
    )
