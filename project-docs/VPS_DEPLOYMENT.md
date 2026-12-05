# Подготовка к VPS

## Границы этапа

Этот документ и unit-файл готовят развёртывание на Ubuntu 24.04 LTS. На этом этапе VPS не подключается, команды на нём не выполняются, а сервис не запускается. Развёртывание — отдельный этап и требует отдельного разрешения.

## Блокер Google Drive

Сквозная проверка подтвердила доступ к Telegram и Google Sheets: тестовая строка была записана и прочитана, уведомление владельцу отправлено. Тестовый ID: `API-TEST-07b29d52-add9-4ed0-baab-6cedc2df0b15`.

Папка Drive находится в My Drive. Сервисный аккаунт может читать папку и создавать папки, но загрузка файла завершается HTTP 403: у сервисного аккаунта нет квоты хранения. До выпуска необходимо либо использовать папку в Shared Drive, доступную сервисному аккаунту с ролью для добавления файлов, либо выбрать пользовательский OAuth и адаптировать авторизацию. Пока загрузка файла не прошла сквозную проверку, нельзя считать обработку заявок с вложениями готовой.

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

- [ ] Выбрана и проверена схема загрузки файлов в Drive; тестовый файл действительно загружен сервисным аккаунтом или выбранной OAuth-учётной записью.
- [ ] Сервисный аккаунт имеет доступ к таблице и целевой папке; владелец может открыть ссылки на файлы.
- [ ] `OWNER_TELEGRAM_ID` корректен, владелец ранее открыл чат с ботом.
- [ ] Секреты находятся только в `/etc/tg-request-bot/`; файлы доступны сервисному пользователю и недоступны остальным.
- [ ] `DATABASE_PATH` указывает на каталог состояния, доступный для записи только сервису; настроено резервное копирование SQLite и Google-данных.
- [ ] Перед выпуском на целевой версии репозитория проходят `uv run pytest -q` и `uv run python -m compileall -q src tests`.
- [ ] Unit проходит `systemd-analyze verify`; проверены старт, перезапуск, остановка и журналы на тестовом сервере.
- [ ] Известно, что незавершённый FSM-диалог теряется при перезапуске процесса.
- [ ] Владелец отдельно разрешил этап развёртывания. Успешные локальные тесты и подготовленный unit не являются разрешением запускать VPS.
