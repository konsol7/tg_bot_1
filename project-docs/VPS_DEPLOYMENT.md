# Развёртывание и обновление на VPS

Инструкция описывает проект в `/opt/tg_bot_1`, виртуальное окружение `venv/`, Telegram Long Polling, Google Sheets через сервисный аккаунт и Google Drive через OAuth владельца.

**Текущая установка владельца VPS:** systemd запускает бота от `root`, читает `/opt/tg_bot_1/.env` и использует `/opt/tg_bot_1/venv/bin/tg-request-bot`. Для обычного обновления следуйте разделу 6 и не заменяйте установленный systemd unit. Файл `deploy/systemd/tg-request-bot.service` в репозитории — более защищённый вариант для новой установки/отдельного перехода: он использует пользователя `tg-request-bot` и EnvironmentFile в `/etc`. Не устанавливайте его поверх текущей службы без отдельной миграции конфигурации.

`.env`, ключи Google, OAuth-токен и SQLite-база игнорируются Git. На текущем VPS `.env` находится внутри каталога проекта, поэтому особенно важно проверять список staged-файлов перед каждым коммитом.

## Как устроен запуск

Входная точка приложения — `src/tg_request_bot/main.py`. Не запускайте файл напрямую. Команда из корня проекта:

```sh
./venv/bin/tg-request-bot
```

Для постоянной работы используйте systemd-службу `tg-request-bot.service`. Её `ExecStart` запускает эту же команду, автоматически перезапускает процесс при сбое и поддерживает запуск после перезагрузки VPS.

## Перед началом

Понадобятся:

- VPS с Ubuntu 24.04 LTS, Python 3.12 и исходящим HTTPS-доступом.
- Доступ по SSH с правами `sudo`.
- Telegram bot token и Telegram ID владельца. Владелец должен сначала открыть чат с ботом.
- Google Sheet ID и сервисный аккаунт с правом редактирования таблицы. Таблицу нужно расшарить на email сервисного аккаунта.
- Включённый Google Drive API, OAuth-клиент Google типа «Desktop app» и OAuth-токен владельца с областью `drive.file`.
- Доступ к репозиторию GitHub. Не используйте пароль GitHub в Git-командах: для приватного репозитория настройте SSH deploy key или иной утверждённый способ аутентификации. Не помещайте токен в URL.

Бот использует один экземпляр процесса и SQLite. Не запускайте одновременно systemd-службу и ручную команду.

## 1. Подключиться и проверить сервер

На своём компьютере подключитесь:

```sh
ssh root@АДРЕС_ВАШЕГО_VPS
```

На сервере проверьте Ubuntu и Python:

```sh
cat /etc/os-release
python3.12 --version
```

Установите нужные системные пакеты:

```sh
sudo apt update
sudo apt install --yes git python3.12 python3.12-venv
```

Входящие порты для бота не нужны: Telegram updates получает через Long Polling.

## 2. Получить код из GitHub

Для первой установки клонируйте репозиторий в каталог, который использует systemd unit. Выберите только одну команду в зависимости от доступа к репозиторию.

```sh
sudo git clone https://github.com/konsol7/tg_bot_1.git /opt/tg_bot_1
```

Для приватного репозитория после настройки SSH deploy key для пользователя, под которым запускается Git (в этих примерах — root):

```sh
sudo git clone git@github.com:konsol7/tg_bot_1.git /opt/tg_bot_1
```

Если каталог `/opt/tg_bot_1` уже существует, **не клонируйте поверх него**. Сначала проверьте состояние и коммит:

```sh
cd /opt/tg_bot_1
git status --short
git rev-parse --short HEAD
git remote -v
```

Локальная папка `venv/` — виртуальное окружение, не исходный код; Git её игнорирует. `.env`, ключи Google, OAuth-токен, SQLite-базу и другие секреты нельзя добавлять в GitHub.

Если `git fetch` запрашивает пароль или завершается ошибкой аутентификации, не вводите пароль аккаунта: GitHub его для Git-операций не принимает. Проверьте, публичен ли репозиторий. Для приватного репозитория настройте SSH-ключ с доступом только на чтение и подключите его к GitHub как deploy key. Не отправляйте токены в чат и не сохраняйте их в URL remote.

## 3. Установить зависимости в `venv/`

Установите `uv` в отдельную системную среду:

```sh
sudo python3.12 -m venv /opt/uv
sudo /opt/uv/bin/python -m pip install uv
/opt/uv/bin/uv --version
```

Создайте `venv/` проекта и установите зависимости строго по lock-файлу:

```sh
cd /opt/tg_bot_1
sudo env UV_PROJECT_ENVIRONMENT=/opt/tg_bot_1/venv \
  /opt/uv/bin/uv sync --frozen --no-dev
```

Проверьте, что точка входа создалась:

```sh
test -x /opt/tg_bot_1/venv/bin/tg-request-bot \
  && echo "Запускатель найден" \
  || echo "Запускатель не найден — проверьте uv sync"
```

## 4. Подготовить конфигурацию и секреты

Служба читает переменные из `/etc/tg-request-bot/tg-request-bot.env`. Создайте закрытый каталог и файл:

```sh
sudo useradd --system --group --no-create-home \
  --home-dir /nonexistent --shell /usr/sbin/nologin tg-request-bot
sudo install -d -o root -g tg-request-bot -m 0750 /etc/tg-request-bot
sudo install -d -o tg-request-bot -g tg-request-bot -m 0700 \
  /var/lib/tg-request-bot
sudo nano /etc/tg-request-bot/tg-request-bot.env
```

Если пользователь `tg-request-bot` уже создан, `useradd` сообщит об этом; повторно создавать пользователя не нужно.

Заполните файл без кавычек, заменив значения на свои. Секреты вводятся непосредственно на VPS и не отправляются в чат:

```ini
BOT_TOKEN=ВАШ_НОВЫЙ_TELEGRAM_BOT_TOKEN
OWNER_TELEGRAM_ID=ВАШ_TELEGRAM_ID
GOOGLE_SHEET_ID=ID_ВАШЕЙ_GOOGLE_ТАБЛИЦЫ
GOOGLE_SERVICE_ACCOUNT_FILE=/etc/tg-request-bot/google-service-account.json
GOOGLE_DRIVE_OAUTH_TOKEN_FILE=/var/lib/tg-request-bot/google-drive-oauth-token.json
DATABASE_PATH=/var/lib/tg-request-bot/requests.sqlite3
MAX_FILES=5
MAX_FILE_SIZE_MB=20
LOG_LEVEL=INFO
```

`GOOGLE_DRIVE_OAUTH_CLIENT_FILE` нужен для запуска браузерной авторизации, обычно на доверенном компьютере владельца. Уже работающей службе нужен OAuth token file, указанный выше.

### Ключ сервисного аккаунта Sheets

Рекомендуемое расположение JSON-ключа — `/etc/tg-request-bot/google-service-account.json`, вне Git-репозитория. Передайте его на VPS защищённым каналом. Если сейчас он находится в `/opt/tg_bot_1/service_account.json`, скопируйте его с ограниченными правами:

```sh
sudo install -o root -g tg-request-bot -m 0640 \
  /opt/tg_bot_1/service_account.json \
  /etc/tg-request-bot/google-service-account.json
```

Путь в `GOOGLE_SERVICE_ACCOUNT_FILE` должен точно совпадать с фактическим расположением файла. Не выводите JSON-ключ в терминал, журнал или чат.

### OAuth-токен Google Drive

На доверенном компьютере владельца настройте `.env` на путь к OAuth client JSON и выполните из корня проекта:

```sh
uv run tg-request-bot-authorize-drive
```

В браузере войдите в Google-аккаунт владельца и разрешите приложению доступ. Безопасно перенесите созданный `google-drive-oauth-token.json` на VPS. Не переносите OAuth client JSON, если он не нужен для повторной авторизации на сервере.

После создания каталога `/var/lib/tg-request-bot` установите token file так:

```sh
sudo install -o tg-request-bot -g tg-request-bot -m 0600 \
  /ПУТЬ/К/google-drive-oauth-token.json \
  /var/lib/tg-request-bot/google-drive-oauth-token.json
```

OAuth-токен содержит доступ к Drive: храните его вне репозитория, ограничьте права и никогда не публикуйте. Убедитесь, что у Google-аккаунта владельца есть свободная квота Drive; загружаемые файлы остаются закрытыми.

Ограничьте доступ к файлу переменных:

```sh
sudo chown root:tg-request-bot \
  /etc/tg-request-bot/tg-request-bot.env
sudo chmod 0640 /etc/tg-request-bot/tg-request-bot.env
```

## 5. Установить и запустить systemd-службу

Убедитесь, что `deploy/systemd/tg-request-bot.service` указывает на `/opt/tg_bot_1` и `/opt/tg_bot_1/venv`. Установите unit и проверьте его:

```sh
cd /opt/tg_bot_1
sudo install -o root -g root -m 0644 \
  deploy/systemd/tg-request-bot.service \
  /etc/systemd/system/tg-request-bot.service
sudo systemd-analyze verify \
  /etc/systemd/system/tg-request-bot.service
```

Сделайте исходный код доступным сервисному пользователю для чтения:

```sh
sudo chown -R root:tg-request-bot /opt/tg_bot_1
sudo chmod -R u=rwX,g=rX,o= /opt/tg_bot_1
```

Команда меняет владельца файлов в каталоге проекта, но оставляет секреты вне него. Убедитесь, что `venv/bin/tg-request-bot` остаётся исполняемым.

Запустите службу и настройте автозапуск:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now tg-request-bot.service
sudo systemctl status --no-pager tg-request-bot.service
```

Убедитесь, что состояние — `active (running)`. Для нового пользователя встроенная кнопка Start начинает анкету. Вернувшийся пользователь открывает кнопку «Меню» и видит собственные заявки, черновик (если он есть), создание новой заявки и редактирование доступных заявок. Владелец дополнительно видит панель; команда `/admin` остаётся альтернативой. Менять статус и открывать панель может только владелец.

Для просмотра журнала:

```sh
sudo journalctl -u tg-request-bot.service -n 100 --no-pager
sudo journalctl -u tg-request-bot.service -f
```

Управление службой:

```sh
sudo systemctl stop tg-request-bot.service
sudo systemctl restart tg-request-bot.service
sudo systemctl disable --now tg-request-bot.service
```

## 6. Полный цикл обновления: VS Code → GitHub → VPS

Повторяйте этот порядок при каждом изменении. Не отправляйте `.env`, Google JSON-ключи, OAuth-токены, базу данных или `venv/` в GitHub.

### 6.1 Проверить и отправить изменения из VS Code (Windows)

Откройте PowerShell в корне проекта:

```powershell
Set-Location C:\Users\greed\Desktop\proekt\tg_bot_1
git status --short
uv run pytest -q
uv run python -m compileall -q src tests
git diff --check
```

Если проверки прошли, добавьте изменения и проверьте, что именно попадёт в коммит:

```powershell
git add -A
git diff --cached --check
git diff --cached --name-only
git status --short
```

В списке не должно быть `.env`, `credentials/`, `secrets/`, `data/`, `venv/`, JSON-ключей или OAuth-токенов. `.gitignore` исключает обычные файлы конфигурации и данных, но всё равно всегда проверяйте staged-список. Если случайно добавили секретный файл, снимите его со staging, заменив `ПУТЬ_К_ФАЙЛУ` на фактический путь:

```powershell
git restore --staged -- ПУТЬ_К_ФАЙЛУ
```

После проверки создайте коммит и отправьте ветку `main`:

```powershell
git commit -m "Кратко описать изменение"
git push origin main
git status -sb
```

Убедитесь, что push завершился без ошибки и ветка синхронизирована с `origin/main`. Если push отклонён, не используйте `--force`: сначала выполните `git fetch origin` и разберитесь с состоянием веток.

### 6.2 Обновить код на текущем VPS

Подключитесь к VPS и перейдите в каталог проекта:

```sh
ssh root@АДРЕС_ВАШЕГО_VPS
cd /opt/tg_bot_1
```

Перед загрузкой проверьте локальное состояние, затем получите сведения с GitHub:

```sh
git status --short
git fetch origin
git status -sb
```

Если `git status --short` показывает изменённые отслеживаемые файлы, остановитесь и выясните, что менялось на сервере. Не используйте `git reset --hard` и не удаляйте файлы для исправления ситуации. Строка `?? venv/` означает локальное виртуальное окружение: не добавляйте и не удаляйте его; после обновления `.gitignore` оно игнорируется. Если рабочая копия чистая, а `status -sb` показывает `behind`, выполните:

```sh
git pull --ff-only origin main
git status --short
git rev-parse --short HEAD
```

`git pull --ff-only` остановится, если локальная и удалённая ветки разошлись. После успешного обновления `git status --short` должен быть пустым, а `HEAD` — соответствовать свежей версии `origin/main`.

### 6.3 Обновить виртуальное окружение и перезапустить бота

Установите зависимости и текущую версию проекта из lock-файла в существующее окружение:

```sh
sudo env UV_PROJECT_ENVIRONMENT=/opt/tg_bot_1/venv \
  /opt/uv/bin/uv sync --frozen --no-dev
```

Это использует существующий `venv/`; не удаляйте и не пересоздавайте его. Если `/opt/uv/bin/uv` отсутствует, остановитесь и проверьте установку `uv` по разделу 3, не заменяйте команду случайным `pip install`.

Затем перезапустите установленную службу и проверьте её состояние и журнал:

```sh
sudo systemctl restart tg-request-bot.service
sudo systemctl status --no-pager tg-request-bot.service
sudo journalctl -u tg-request-bot.service -n 100 --no-pager
```

Нормальный результат — `active (running)` и запись `Start polling` без последующих ошибок запуска. После этого проверьте интерфейс в Telegram:

- Новый пользователь нажимает встроенную кнопку Start — бот начинает анкету; отправлять тестовую заявку в рабочую таблицу необязательно.
- Вернувшийся пользователь видит постоянную кнопку «Меню». В нём доступны его последние 10 заявок, новая заявка и черновик, если он есть.
- Откройте «Мои заявки» и проверьте, что отображаются статус и подробности только заявок текущего Telegram-аккаунта. Обычный пользователь не должен видеть панель администратора.
- Владелец открывает панель кнопкой в меню или командой `/admin`; доступ и действия панели проверяются по Telegram ID владельца.
- Редактирование отправленной заявки разрешено в пределах 48 часов после отправки. Проверяйте эту возможность на тестовой заявке: сохранение редактирования отправляет владельцу уведомление, а удаление файла перемещает его в корзину Google Drive. Не меняйте реальные заявки только ради проверки.

Для обновления Python-кода не нужно выполнять `systemctl daemon-reload`: systemd unit текущей установки уже загружен отдельно в `/etc/systemd/system/`. Не копируйте поверх него `deploy/systemd/tg-request-bot.service`: этот файл предполагает другого пользователя и расположение `.env` в `/etc`. Если вы отдельно решите перейти на более защищённую конфигурацию, сначала перенесите секреты и проверьте права по разделам 4–5; это отдельная миграция, не обычное обновление кода.

## Если бот не запускается

Сначала проверьте службу и последние сообщения журнала:

```sh
sudo systemctl status tg-request-bot.service --no-pager
sudo journalctl -u tg-request-bot.service -n 100 --no-pager
```

Для текущей установки владельца проверьте наличие файла настроек и запускателя, не печатая содержимое `.env`:

```sh
sudo test -r /opt/tg_bot_1/.env && echo ".env доступен"
sudo test -x /opt/tg_bot_1/venv/bin/tg-request-bot && echo "Запускатель доступен"
```

Для отдельной конфигурации с пользователем `tg-request-bot` проверяются другие пути:

```sh
sudo -u tg-request-bot test -r /etc/tg-request-bot/tg-request-bot.env
sudo -u tg-request-bot test -r /etc/tg-request-bot/google-service-account.json
sudo -u tg-request-bot test -r /var/lib/tg-request-bot/google-drive-oauth-token.json
sudo -u tg-request-bot test -x /opt/tg_bot_1/venv/bin/tg-request-bot
```

Частые причины сбоя: ошибочный путь в переменной окружения, недоступный сервисному пользователю JSON-файл, OAuth-токен не перенесён или не обновляется, у сервисного аккаунта нет доступа к таблице, у Drive-аккаунта закончилась квота либо установлен неправильный Python/venv. Не присылайте в чат `.env`, JSON-ключ, OAuth-токен или полный вывод, если в нём присутствуют секреты.

## Проверочный список

- [ ] Репозиторий и запущенный коммит соответствуют нужной версии.
- [ ] `venv/` создан из `uv.lock`, команда запуска существует.
- [ ] systemd `WorkingDirectory` — `/opt/tg_bot_1`, `ExecStart` — `/opt/tg_bot_1/venv/bin/tg-request-bot`.
- [ ] Текущая установка использует `/opt/tg_bot_1/.env`; при отдельной защищённой конфигурации — закрытый EnvironmentFile в `/etc/tg-request-bot/`.
- [ ] JSON-ключ Sheets и OAuth token Drive не находятся в публикуемых Git-коммитах.
- [ ] Сервис имеет доступ к Google Sheet и OAuth token file; SQLite остаётся в настроенном `DATABASE_PATH`.
- [ ] `systemctl status` показывает `active (running)`; новый пользователь начинает анкету сразу после встроенной кнопки Start.
- [ ] Вернувшийся пользователь открывает «Меню», видит свои последние заявки, черновик (если есть) и действие для новой заявки.
- [ ] Просмотр и редактирование заявки из меню работают только для Telegram ID владельца этой заявки; изменить отправленную заявку можно не позднее 48 часов.
- [ ] Удалённое вложение исчезает из заявки и перемещается в корзину Drive; владелец получает уведомление с описанием изменений.
- [ ] Владелец видит панель и `/admin`, список заявок и действия смены статуса; обычный пользователь не видит админ-пункт и не имеет доступа к панели.
- [ ] Проверено резервное копирование SQLite. Вложения хранятся в Google Drive, а не на диске VPS.

## Особенности эксплуатации

- Запускайте один экземпляр бота: параллельные процессы не рассчитаны на общую SQLite-очередь.
- FSM хранится в памяти; незавершённый разговор сбрасывается при перезапуске.
- При неоднозначном сетевом сбое повтор уведомления может привести к повторной доставке сообщения.
- Контролируйте Drive-квоту и наличие свободного места для SQLite, логов и ОС.
- Если токен Telegram попал в чат, GitHub или журнал, отзовите его через BotFather и безопасно обновите EnvironmentFile на VPS.
