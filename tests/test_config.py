import pytest

from tg_request_bot.config import ConfigurationError, Settings


def valid_settings() -> dict[str, str]:
    return {
        "BOT_TOKEN": "123456:example-token",
        "OWNER_TELEGRAM_ID": "123456789",
        "GOOGLE_SHEET_ID": "sheet-id",
        "GOOGLE_SERVICE_ACCOUNT_FILE": "credentials/service-account.json",
    }


def test_settings_parse_required_values_and_defaults() -> None:
    settings = Settings.from_mapping(valid_settings())

    assert settings.owner_telegram_id == 123456789
    assert settings.database_path.as_posix() == "data/requests.sqlite3"
    assert settings.max_files == 5
    assert settings.max_file_size_mb == 20
    assert settings.max_attachment_storage_gb == 10
    assert settings.attachment_retention_days == 30
    assert settings.attachment_storage_path.as_posix() == "data/attachments"
    assert settings.log_level == "INFO"


def test_settings_report_missing_required_names_without_values() -> None:
    with pytest.raises(ConfigurationError, match="BOT_TOKEN") as error:
        Settings.from_mapping({})

    assert "example-token" not in str(error.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OWNER_TELEGRAM_ID", "not-a-number"),
        ("MAX_FILES", "0"),
        ("MAX_FILE_SIZE_MB", "-1"),
        ("MAX_ATTACHMENT_STORAGE_GB", "0"),
        ("ATTACHMENT_RETENTION_DAYS", "0"),
        ("ATTACHMENT_STORAGE_PATH", " "),
        ("LOG_LEVEL", "TRACE"),
    ],
)
def test_settings_reject_invalid_values(name: str, value: str) -> None:
    values = valid_settings()
    values[name] = value

    with pytest.raises(ConfigurationError):
        Settings.from_mapping(values)
