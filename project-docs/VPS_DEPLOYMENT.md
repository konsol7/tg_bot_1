# Подготовка к VPS

## Границы этапа

Этот документ и unit-файл готовят развёртывание на Ubuntu 24.04 LTS. VPS ассистентом не подключался и не изменялся; владелец планирует загрузить и запустить бота самостоятельно.

## Состояние интеграций

Сквозная проверка подтвердила доступ к Telegram и Google Sheets: тестовая строка была записана и прочитана, уведомление владельцу отправлено. Тестовый ID: `API-TEST-07b29d52-add9-4ed0-baab-6cedc2df0b15`.

Повторная загрузка через сервисный аккаунт завершилась HTTP 403 из-за его квоты. Код переведён на OAuth владельца для Drive; сервисный аккаунт используется только для Sheets. 06.12.2026 OAuth-схема прошла живую backend-проверку на синтетической заявке `TEST-OAUTH-a671f540-235e-4f99-bfe4-e9fbf5b9f6ad`: тестовый файл загружен в Drive, строка записана в Sheets, уведомление отправлено владельцу. Полный клиентский FSM-диалог не проверялся; VPS не подключался.

Тестовые строки и связанные тестовые объекты оставлены в Google Drive, Sheets и Telegram. Проверьте и удаляйте их вручную только если они больше не нужны.

## Требования к серверу

- Ubuntu 24.04 LTS с Python 3.12 и исходящим HTTPS-доступом к Telegram и Google API.
- Входящие порты не требуются: бот использует Telegram Long Polling.
- Один экземпляр сервиса. SQLite-очередь не рассчитана на одновременную работу нескольких VPS/процессов.
- Отдельный системный пользователь `tg-request-bot` без интерактивного входа.
- Раздельное хранение кода, секретов Google и SQLite-базы.

## Подготовка файлов и зависимостей

Команды ниже предназначены для выполнения администратором на целевой VPS после отдельного разрешения на развёртывание.

1. Установить системные пакеты Python и Git:

   ```sh
   sudo apt update
   sudo apt install --yes git python3.12 python3.12-venv
   ```

2. Установить `uv` в отдельное виртуальное окружение и проверить версию:

   ```sh
   sudo python3.12 -m venv /opt/uv
   sudo /opt/uv/bin/python -m pip install uv
   /opt/uv/bin/uv --version
   ```

3. Создать системного пользователя и закрытые каталоги:

   ```sh
   sudo useradd --system --group --no-create-home \
     --home-dir /nonexistent --shell /usr/sbin/nologin tg-request-bot
   sudo install -d -o root -g tg-request-bot -m 0750 /etc/tg-request-bot
   sudo install -d -o tg-request-bot -g tg-request-bot -m 0700 \
     /var/lib/tg-request-bot
   ```

4. Получить из доверенного источника нужную версию репозитория в `/opt/tg-request-bot`. Не переносить `.env`, ключ JSON, базу данных, `.venv` или `.vscode` из рабочей копии. Установить зависимости строго по lock-файлу:

   ```sh
   sudo git clone <REPOSITORY_URL> /opt/tg-request-bot
   cd /opt/tg-request-bot
   sudo /opt/uv/bin/uv sync --frozen --no-dev
   sudo chown -R root:tg-request-bot /opt/tg-request-bot
   sudo chmod -R u=rwX,g=rX,o= /opt/tg-request-bot
   ```

   Если репозиторий приватный, доступ к нему настраивается вне этого документа; не помещать токен доступа в URL команды.

## Секреты и настройки

- Не копировать локальный `.env` на VPS автоматически и не отправлять его в чат.
- Создать `/etc/tg-request-bot/tg-request-bot.env` на VPS, используя `.env.example` как перечень имён настроек; заполнить секреты непосредственно на сервере через защищённый редактор.
- `GOOGLE_SERVICE_ACCOUNT_FILE` должен указывать на абсолютный путь `/etc/tg-request-bot/google-service-account.json`; сервисный аккаунт получает доступ только к таблице Sheets.
- Передать JSON-ключ сервисного аккаунта безопасным каналом, не через Git или чат. После передачи выставить владельца `root:tg-request-bot`, режим `0640`; каталог `/etc/tg-request-bot` должен быть доступен группе сервиса для чтения и закрыт для остальных.
- В Google Cloud создать OAuth-клиент типа «Desktop app» и включить Google Drive API. На доверенном компьютере владельца положить клиентский JSON в `credentials/` и запустить `uv run tg-request-bot-authorize-drive`; войти в нужный Google-аккаунт и подтвердить доступ.
- Передать созданный `google-drive-oauth-token.json` на VPS защищённым каналом в `/etc/tg-request-bot/google-drive-oauth-token.json`. Не копировать его в Git или чат; выставить владельца `root:tg-request-bot` и режим `0640`.
- `GOOGLE_DRIVE_OAUTH_TOKEN_FILE` задать как `/etc/tg-request-bot/google-drive-oauth-token.json`. `drive.file` разрешает приложению работать со своими файлами; приложение создаёт закрытую папку `Telegram request bot` в Drive владельца.
- Убедиться, что в Drive владельца достаточно свободной квоты. Не включать публичный доступ к файлам.
- `DATABASE_PATH` задать как `/var/lib/tg-request-bot/requests.sqlite3`.
- Ограничить файл переменных владельцем `root:tg-request-bot` и режимом `0640`.
- Значения `BOT_TOKEN`, Google IDs, Telegram ID и содержимое ключа не выводить в логи или команды диагностики.

## Установка и проверка systemd unit

Unit находится в `deploy/systemd/tg-request-bot.service`. Установить и проверить его можно так:

```sh
sudo install -o root -g root -m 0644 \
  /opt/tg-request-bot/deploy/systemd/tg-request-bot.service \
  /etc/systemd/system/tg-request-bot.service
sudo systemd-analyze verify /etc/systemd/system/tg-request-bot.service
```

До отдельного разрешения на развёртывание не выполнять `systemctl enable` или `systemctl start`. После разрешения порядок запуска, статуса и журналов:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now tg-request-bot.service
sudo systemctl status --no-pager tg-request-bot.service
sudo journalctl -u tg-request-bot.service -n 100 --no-pager
```

Сервис автоматически перезапускается при аварийном завершении. Для остановки и отключения:

```sh
sudo systemctl disable --now tg-request-bot.service
```

## Предрелизный чек-лист

- [ ] Сервисный аккаунт имеет доступ только к Google Sheets; OAuth-токен Drive установлен вне репозитория и доступен сервисному пользователю.
- [ ] Живая проверка подтвердила загрузку файла в Drive владельца, строку Sheets со ссылкой и уведомление Telegram.
- [ ] Подтверждена доступная квота Drive; локальное хранение вложений на VPS не используется.
- [ ] `OWNER_TELEGRAM_ID` корректен, владелец ранее открыл чат с ботом.
- [ ] Секреты находятся только в `/etc/tg-request-bot/`; файлы доступны сервисному пользователю и недоступны остальным.
- [ ] `DATABASE_PATH` находится в каталоге состояния, доступном только сервису; настроено резервное копирование SQLite.
- [ ] Перед выпуском на целевой версии репозитория проходят `uv run pytest -q` и `uv run python -m compileall -q src tests`.
- [ ] Unit проходит `systemd-analyze verify`; проверены старт, перезапуск, остановка и журналы на тестовом сервере.
- [ ] Известно, что незавершённый FSM-диалог теряется при перезапуске процесса.
- [ ] Владелец отдельно разрешил этап развёртывания. Успешные локальные тесты и подготовленный unit не являются разрешением запускать VPS.
