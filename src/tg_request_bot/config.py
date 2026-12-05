import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigurationError(ValueError):
    """Raised when required application settings are missing or invalid."""


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    owner_telegram_id: int
    google_sheet_id: str
    google_service_account_file: Path
    database_path: Path
    max_files: int
    max_file_size_mb: int
    log_level: str
    attachment_storage_path: Path = Path("data/attachments")
    max_attachment_storage_gb: int = 10
    attachment_retention_days: int = 30

    @classmethod
    def from_mapping(cls, values: Mapping[str, str]) -> "Settings":
        required = (
            "BOT_TOKEN",
            "OWNER_TELEGRAM_ID",
            "GOOGLE_SHEET_ID",
            "GOOGLE_SERVICE_ACCOUNT_FILE",
        )
        missing = [key for key in required if not values.get(key, "").strip()]
        if missing:
            names = ", ".join(missing)
            raise ConfigurationError(f"Missing required settings: {names}.")

        log_level = values.get("LOG_LEVEL", "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigurationError(
                "LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL."
            )

        attachment_storage_path = values.get(
            "ATTACHMENT_STORAGE_PATH",
            "data/attachments",
        ).strip()
        if not attachment_storage_path:
            raise ConfigurationError(
                "ATTACHMENT_STORAGE_PATH must not be empty."
            )

        return cls(
            bot_token=values["BOT_TOKEN"].strip(),
            owner_telegram_id=_positive_int(
                values["OWNER_TELEGRAM_ID"], "OWNER_TELEGRAM_ID"
            ),
            google_sheet_id=values["GOOGLE_SHEET_ID"].strip(),
            google_service_account_file=Path(
                values["GOOGLE_SERVICE_ACCOUNT_FILE"].strip()
            ).expanduser(),
            database_path=Path(
                values.get("DATABASE_PATH", "data/requests.sqlite3").strip()
            ).expanduser(),
            max_files=_positive_int(values.get("MAX_FILES", "5"), "MAX_FILES"),
            max_file_size_mb=_positive_int(
                values.get("MAX_FILE_SIZE_MB", "20"), "MAX_FILE_SIZE_MB"
            ),
            log_level=log_level,
            attachment_storage_path=Path(attachment_storage_path).expanduser(),
            max_attachment_storage_gb=_positive_int(
                values.get("MAX_ATTACHMENT_STORAGE_GB", "10"),
                "MAX_ATTACHMENT_STORAGE_GB",
            ),
            attachment_retention_days=_positive_int(
                values.get("ATTACHMENT_RETENTION_DAYS", "30"),
                "ATTACHMENT_RETENTION_DAYS",
            ),
        )

    @classmethod
    def load(cls, env_file: Path = Path(".env")) -> "Settings":
        load_dotenv(dotenv_path=env_file, override=False)
        return cls.from_mapping(os.environ)


def _positive_int(value: str, name: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise ConfigurationError(f"{name} must be a positive integer.") from error
    if parsed <= 0:
        raise ConfigurationError(f"{name} must be a positive integer.")
    return parsed
