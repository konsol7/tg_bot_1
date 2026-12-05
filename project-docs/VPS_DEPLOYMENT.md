# Подготовка к VPS

## Границы этапа

Этот документ и unit-файл готовят развёртывание на Ubuntu 24.04 LTS. На этом этапе VPS не подключается, команды на нём не выполняются, а сервис не запускается. Развёртывание — отдельный этап и требует отдельного разрешения.

## Состояние хранения вложений

Сквозная проверка подтвердила доступ к Telegram и Google Sheets: тестовая строка была записана и прочитана, уведомление владельцу отправлено. Тестовый ID: `API-TEST-07b29d52-add9-4ed0-baab-6cedc2df0b15`.

Загрузка файла в My Drive ранее завершилась HTTP 403 из-за отсутствия квоты хранения у сервисного аккаунта. Google Drive для файлов удалён из приложения: вложения сохраняются в локальном каталоге и отправляются владельцу через Telegram. Реальная сквозная проверка этого потока ещё не выполнялась. VPS не подключался, и развёртывание по-прежнему требует отдельного разрешения.

Квота вложений — 10 ГБ, хранение — 30 дней после успешной доставки владельцу. При заполнении квоты заявка остаётся в очереди; требуется освободить место, после чего повторы продолжатся. Заявленные 20 ГБ — ёмкость диска VPS, свободное место ещё не проверено; ОС, база, журналы и резервные копии уменьшают доступный объём.

Тестовая строка и связанная пустая папка оставлены в Google. Лишняя диагностическая папка перемещена в корзину.

## Требования к серверу

- Ubuntu 24.04 LTS с Python 3.12 и исходящим HTTPS-доступом к Telegram и Google API.
- Входящие порты не требуются: бот использует Telegram Long Polling.
- Один экземпляр сервиса. SQLite-очередь не рассчитана на одновременную работу нескольких VPS/процессов.
- Отдельный системный пользователь `tg-request-bot` без интерактивного входа.
- Раздельное хранение кода, конфигурации, ключа сервисного аккаунта и SQLite-базы.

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
- `GOOGLE_SERVICE_ACCOUNT_FILE` должен указывать на абсолютный путь `/etc/tg-request-bot/google-service-account.json`.
- Передать JSON-ключ на VPS безопасным каналом, не через Git или чат. После передачи выставить владельца `root:tg-request-bot`, режим `0640`; каталог `/etc/tg-request-bot` должен быть доступен группе сервиса для чтения и закрыт для остальных.
- `DATABASE_PATH` задать как `/var/lib/tg-request-bot/requests.sqlite3`.
- `ATTACHMENT_STORAGE_PATH` задать как `/var/lib/tg-request-bot/attachments`; каталог создаётся приложением с закрытыми правами.
- `MAX_ATTACHMENT_STORAGE_GB=10` и `ATTACHMENT_RETENTION_DAYS=30` оставить явно заданными либо использовать значения по умолчанию.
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

- [ ] Сервисный аккаунт имеет доступ к Google Sheets; Google Drive для вложений не требуется.
- [ ] Проверено фактическое свободное место и достаточно ли его с учётом квоты 10 ГБ, ОС, базы и резервных копий.
- [ ] Путь `ATTACHMENT_STORAGE_PATH` доступен сервисному пользователю; проверены квота, доставка файлов владельцу и удаление только после срока хранения.
- [ ] `OWNER_TELEGRAM_ID` корректен, владелец ранее открыл чат с ботом.
- [ ] Секреты находятся только в `/etc/tg-request-bot/`; файлы доступны сервисному пользователю и недоступны остальным.
- [ ] `DATABASE_PATH` и `ATTACHMENT_STORAGE_PATH` находятся в каталоге состояния, доступном только сервису; настроено резервное копирование SQLite и файлов.
- [ ] Перед выпуском на целевой версии репозитория проходят `uv run pytest -q` и `uv run python -m compileall -q src tests`.
- [ ] Unit проходит `systemd-analyze verify`; проверены старт, перезапуск, остановка и журналы на тестовом сервере.
- [ ] Известно, что незавершённый FSM-диалог теряется при перезапуске процесса.
- [ ] Владелец отдельно разрешил этап развёртывания. Успешные локальные тесты и подготовленный unit не являются разрешением запускать VPS.
