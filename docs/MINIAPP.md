# Telegram Mini App FRAGFLOW AI

Mini App — веб-интерфейс бота `@fragflow_ai_bot`, который открывается прямо внутри Telegram. Он повторяет мастер бота (игра → стиль → длительность → формат → клипы → музыка → подтверждение → монтаж), но даёт удобные списки файлов, прогресс загрузки, встроенный видеоплеер и скачивание MP4.

> Ядро монтажа (`fragflow/engine/`) не зависит от Telegram. Mini App — ещё одна тонкая оболочка над тем же `run_auto_montage`, что и CLI/бот.

## 1. Что уже умеет

- Экран параметров: игра (9 вариантов), стиль (`clean`/`aggressive`/`smooth`), длительность (15/30/45/60/90 c), формат кадра (16:9, 9:16, 1:1, 4:5).
- Загрузка **нескольких клипов сразу** (выбор файлов или drag & drop) с последовательной отправкой на сервер, прогресс-баром по каждому файлу, проверкой размера/типа на клиенте и на сервере (`ffprobe`), списком загруженного и удалением лишнего.
- Необязательная музыка (MP3, WAV, OGG, M4A, FLAC, AAC, OPUS) с прогрессом загрузки, заменой и удалением.
- Экран подтверждения: сводка параметров, предупреждение о нехватке клипов, переключатель «Отправить ролик в чат с ботом» (по умолчанию включён).
- Запуск монтажа: прогресс по этапам (анализ клипов → анализ музыки → таймлайн → рендер) обновляется опросом `/api/jobs/{id}` раз в секунду, кнопка «Отменить монтаж».
- Экран результата: встроенный `<video>` (H.264 + AAC), статистика (длительность, разрешение, fps, размер, число сегментов), предупреждения, кнопка «Скачать MP4», «Отправить в чат» (если автоотправка была выключена или не удалась), «Создать ещё».
- Если у пользователя уже идёт монтаж (из Mini App или из бота), при открытии приложение сразу показывает его прогресс.
- Тема Telegram: цвета берутся из `--tg-theme-*` переменных с тёмными fallback-значениями.
- Dev-режим для локальной отладки без Telegram (`?dev_user=<id>`).

## 2. Как это устроено

```text
Telegram (WebView)
   │  HTTPS-туннель (cloudflared / nginx / др.)
   ▼
aiohttp.web-сервер Mini App  (fragflow/miniapp/server.py)
   │  middlewares: errors_middleware → auth_middleware
   │  auth: HMAC-SHA256 проверка Telegram WebApp initData
   │  статика: /static/* (index.html, styles.css, app.js, favicon.svg)
   │  API: /api/config, /api/me, /api/drafts…, /api/jobs…
   ▼
DraftManager (fragflow/miniapp/drafts.py)         BotRenderManager (fragflow/bot/jobs.py)
   │  черновики в storage_data/drafts/…              ▲ общий с ботом (та же очередь и воркеры)
   └──────────────── start ──────────────────────────┘
                                                     ▼
                               asyncio.to_thread(run_auto_montage, …) → storage_data/jobs/<id>/result.mp4
```

- `python cli.py miniapp` (`fragflow/miniapp/runner.py`) запускает **в одном процессе** long polling бота (aiogram 3) и HTTP-сервер Mini App на aiohttp. Новых зависимостей сверх `aiogram`/`aiohttp` не требуется.
- Mini App и бот используют **общее хранилище** (`JobStorage`: `storage_data/drafts`, `storage_data/jobs`) и **один `BotRenderManager`**: одна активная задача на пользователя, общая очередь, лимит `MAX_PARALLEL_RENDERS`, отмена, прогресс, отправка в чат.
- Задачи Mini App создаются с `status_message_id=None`, `chat_id=user_id`; если `send_to_chat=true`, по завершении бот присылает видео в чат пользователя обычным `send_video` (fallback — документ). Если автоотправка выключена, ролик можно отправить кнопкой «Отправить в чат» (`POST /api/jobs/{id}/send`).
- Черновики Mini App живут в памяти процесса (реестр `DraftManager`) и на диске; раз в 10 минут фоновая задача удаляет черновики старше `MINIAPP_DRAFT_TTL_HOURS` (по умолчанию 6 ч). У пользователя может быть только один активный черновик: создание нового удаляет предыдущий.
- Результат отдаётся через `web.FileResponse` (поддерживает `Range`-запросы, поэтому в `<video>` работает перемотка). URL для `<video>`/скачивания: `/api/jobs/{id}/video?init_data=…`.

## 3. Авторизация и безопасность

- **`initData` Telegram WebApp**: сервер проверяет подпись `HMAC-SHA256(secret, data_check_string)`, где `secret = HMAC_SHA256(b"WebAppData", bot_token)`. В `data_check_string` входят все поля, кроме `hash`, отсортированные по имени; поле `signature` (если Telegram его прислал) учитывается как обычное поле.
- Проверяются `auth_date` (не старше `MINIAPP_INIT_DATA_MAX_AGE_SECONDS`, по умолчанию 86400 c, и не из будущего более чем на 300 c), наличие `user` с положительным `id`, максимальная длина строки (16 КБ). Ошибки — `401` с русским текстом.
- Источники `initData`: заголовок `X-Telegram-Init-Data`, `Authorization: tma <initData>`, query-параметр `init_data` (нужен для `<video src>` и скачивания, т.к. браузер не умеет добавлять заголовки к медиа-запросам).
- **Токен бота не покидает сервер**: он используется только для проверки подписи и в Bot API; в ответах API, статике и логах его нет (проверено тестами и живыми логами).
- **Dev-режим** (`MINIAPP_DEV_MODE=true` или `--dev`): разрешает `X-Dev-User-Id` / `?dev_user=<id>` **только для loopback-соединений** (`127.0.0.1`, `::1`, `::ffff:127.0.0.1`). Если при этом задан `MINIAPP_PUBLIC_URL`, в лог пишется предупреждение. Не включайте dev-режим на публичном сервере: за туннелем все запросы к локальному серверу могут выглядеть как loopback.
- Все операции с черновиками и задачами проверяют владельца: чужой `draft_id`/`job_id` возвращает `404` (без раскрытия существования). Загрузка клипа/музыки проверяет черновик **до** чтения тела запроса.
- Загрузки: `client_max_size = TELEGRAM_MAX_UPLOAD_MB + 2 МБ` на запрос, сам файл — не больше `TELEGRAM_MAX_UPLOAD_MB`; после сохранения проверяется `ffprobe` (видеопоток, длительность клипа ≤ `MAX_CLIP_DURATION_SECONDS`, аудиопоток для музыки). Неподошедший файл удаляется с диска. Имена файлов на диске генерируются сервером (`clip_001.mp4`, `music.<ext>`), исходное имя используется только как подпись.
- В JSON задачи не попадают внутренние пути (`output`, `artifacts_dir`, `timeline`, `report`) — только белый список полей результата.
- JSON-ошибки API всегда в формате `{"ok": false, "error": "…"}`, включая `404` на неизвестный `/api/*`, `413` при превышении размера и `400` при некорректном JSON.
- `GET /api/health` доступен без авторизации; остальные `/api/*` — только с валидным `initData` (или dev-заголовком в dev-режиме).
- Статика отдаётся с `Cache-Control: no-cache`, чтобы после обновления сервера WebView не залипал на старых `app.js`/`styles.css`.

## 4. API (кратко)

Все ответы — JSON с `"ok": true|false`. Для загрузок — `multipart/form-data`, поле `file`.

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/health` | Проверка живости (без авторизации) |
| GET | `/api/config` | Справочники (игры, стили, длительности, форматы), лимиты, `fps`, `dev_mode`, пользователь |
| GET | `/api/me` | Пользователь, `display_name`, `active_job` |
| GET | `/api/jobs?active=1` | Активная задача (`{job: …|null}`); без `active` — последние задачи (`?limit=…`, 1..50) |
| GET | `/api/jobs/{job_id}` | Состояние задачи |
| POST | `/api/jobs/{job_id}/cancel` | Отмена: `status` = `cancelling` / `cancelled` / `finished` |
| POST | `/api/jobs/{job_id}/send` | Отправить готовый ролик в чат (проверка лимита `TELEGRAM_MAX_SEND_MB`, иначе `413`) |
| GET | `/api/jobs/{job_id}/video` | MP4 (`FileResponse`, Range); для неготовой задачи `409` |
| POST | `/api/drafts` | Создать черновик; тело: `{game, style, duration, format}` (все поля опциональны) |
| GET | `/api/drafts/{draft_id}` | Черновик с клипами, музыкой, `total_duration` |
| PATCH | `/api/drafts/{draft_id}` | Изменить параметры (частичное обновление) |
| DELETE | `/api/drafts/{draft_id}` | Удалить черновик и файлы (`404`, если чужой/нет) |
| POST | `/api/drafts/{draft_id}/clips` | Загрузить клип (`multipart`, поле `file`) → `201` + черновик |
| DELETE | `/api/drafts/{draft_id}/clips/{index}` | Удалить клип по индексу (0-based) |
| POST | `/api/drafts/{draft_id}/music` | Загрузить/заменить музыку (`multipart`, поле `file`) |
| DELETE | `/api/drafts/{draft_id}/music` | Удалить музыку |
| POST | `/api/drafts/{draft_id}/start` | Запустить монтаж; тело: `{send_to_chat?: true}`; `201` + задача, `409` при активной задаче |

Пример запуска через HTTP с `initData`:

```bash
curl -H "X-Telegram-Init-Data: $INIT_DATA" http://127.0.0.1:8088/api/me
curl -F "file=@clip.mp4" -H "X-Telegram-Init-Data: $INIT_DATA" \
  http://127.0.0.1:8088/api/drafts/<draft_id>/clips
```

## 5. Запуск и настройка

Зависимости: `aiogram` и `aiohttp` уже входят в extra `bot` (`pip install -e ".[bot]"`); отдельный extra `miniapp` делает то же самое.

`.env` (см. `.env.example`):

```dotenv
TELEGRAM_BOT_TOKEN=123456789:AA...ваш_токен
TELEGRAM_MODE=polling
MINIAPP_HOST=127.0.0.1
MINIAPP_PORT=8088
MINIAPP_PUBLIC_URL=https://xxxx.trycloudflare.com   # публичный HTTPS-адрес туннеля
MINIAPP_DEV_MODE=false
MINIAPP_INIT_DATA_MAX_AGE_SECONDS=86400
MINIAPP_DRAFT_TTL_HOURS=6
```

Проверка конфигурации без запуска (токен не печатается):

```powershell
python cli.py miniapp --dry-run
```

Запуск бота и Mini App одновременно (остановка — `Ctrl+C`):

```powershell
python cli.py miniapp
# опции: --dry-run, --host, --port, --public-url URL, --dev, --dev-user ID
```

При старте `cli.py miniapp`:
- поднимает HTTP-сервер на `MINIAPP_HOST:MINIAPP_PORT`;
- регистрирует команды бота (включая `/app`) и, если `MINIAPP_PUBLIC_URL` задан и начинается с `https://`, ставит кнопку меню `MenuButtonWebApp` с этим URL; если URL нет — возвращает обычную кнопку со списком команд (`MenuButtonCommands`), чтобы не оставалось нерабочей кнопки от старого туннеля. Telegram применяет смену кнопки меню с задержкой (в живой проверке — от нескольких секунд до десятков секунд), это нормально;
- запускает long polling. Если polling падает, сервер тоже останавливается.

Команда `/app` присылает кнопку «Открыть мини-приложение». Без `MINIAPP_PUBLIC_URL` бот подсказывает, что нужен публичный HTTPS-адрес.

### Публичный HTTPS-адрес (туннель)

Telegram открывает Mini App только по HTTPS с публичным сертификатом. Локальный `http://127.0.0.1:8088` из Telegram недоступен, поэтому для проверки в Telegram нужен туннель.

**Вариант 1 — cloudflared quick tunnel (без аккаунта):**

```powershell
# Скачайте cloudflared-windows-amd64.exe с GitHub Releases Cloudflare
# и запустите туннель на локальный порт Mini App:
.\cloudflared.exe tunnel --url http://127.0.0.1:8088 --no-autoupdate
# В выводе появится адрес вида https://xxxx.trycloudflare.com
```

**Вариант 2 — любой другой HTTPS reverse proxy:** nginx/caddy с Let's Encrypt, ngrok, localhost.run и т.п. Важно: наружу должен быть проксирован именно `http://127.0.0.1:8088`.

Затем укажите адрес в `.env` (`MINIAPP_PUBLIC_URL=https://xxxx.trycloudflare.com`) или запустите:

```powershell
python cli.py miniapp --public-url https://xxxx.trycloudflare.com
```

и откройте бота: в меню появится кнопка «Открыть мини-приложение», также работает команда `/app`. Quick tunnel-адрес меняется при каждом перезапуске `cloudflared` — обновляйте `MINIAPP_PUBLIC_URL` и перезапускайте `cli.py miniapp`. Наружу открывайте только туннель; `MINIAPP_HOST=127.0.0.1` оставляйте локальным.

> `python cli.py bot` (без Mini App) тоже вызывает `configure_bot_ui`: если `MINIAPP_PUBLIC_URL` задан, кнопка меню появится и там, но HTTP-сервер без `cli.py miniapp` работать не будет. Для Mini App используйте именно `cli.py miniapp`.

### Dev-режим (без Telegram)

```powershell
python cli.py miniapp --dev
# откройте в браузере: http://127.0.0.1:8088/?dev_user=1001
```

В dev-режиме `initData` не требуется: фронтенд берёт `dev_user` из query-строки и шлёт `X-Dev-User-Id`, а `<video>` — `?dev_user=`. Сервер принимает такие запросы только с loopback-адресов. Не используйте `--dev` вместе с публичным туннелем.

## 6. Структура кода

```text
fragflow/miniapp/
  __init__.py
  __main__.py        # python -m fragflow.miniapp
  auth.py            # validate_init_data: HMAC-SHA256, InitDataError, MiniAppUser
  drafts.py          # DraftManager: черновики, загрузка, удаление, TTL, start → manager.submit
  errors.py          # MiniAppError(message, status)
  runner.py          # check_miniapp_config, run_miniapp: aiohttp + polling в одном процессе
  server.py          # create_app, маршруты, middlewares, сериализация, фоновый cleanup
  static/
    index.html       # точка входа, telegram-web-app.js
    styles.css       # тема Telegram (--tg-theme-*), компоненты, адаптив
    app.js           # вся логика интерфейса (vanilla JS, без сборки)
    favicon.svg
```

Фронтенд намеренно без сборщика и внешних библиотек (кроме официального `telegram-web-app.js`): DOM строится через безопасный хелпер (`textContent`, без вставки пользовательских данных как HTML), загрузка — через `XMLHttpRequest` с прогрессом, опрос — через `fetch`.

## 7. Ограничения и что не сделано

- Реестры черновиков и задач — **в памяти процесса**: после перезапуска Mini App незавершённые черновики на диске удалит TTL-очистка (`MINIAPP_DRAFT_TTL_HOURS`), а список задач/история станут недоступны через API (готовые файлы в `storage_data/jobs` остаются на диске, но `/api/jobs/{id}` вернёт `404`). Папки завершённых задач автоматически не чистятся.
- Один активный черновик и одна активная задача на пользователя; общий лимит параллельных рендеров — `MAX_PARALLEL_RENDERS` (по умолчанию 1).
- Webhook не реализован (только polling); запускать можно только один экземпляр `cli.py miniapp`/`cli.py bot` на один токен.
- Стили `clean`/`aggressive`/`smooth` по-прежнему только сохраняются в проекте/таймлайне и не меняют визуальный монтаж (пресеты — Phase 5).
- Детектор универсальный: `action_peak`/`movement_peak`, без `kill`/`headshot`.
- Длительность ролика может быть меньше выбранной при нехватке клипов/событий (подтверждено: 12.0 c вместо 15 c при 3 клипах по 6 c) — приложение показывает предупреждение.
- Большие файлы (>20 МБ загрузка, >50 МБ отправка) и локальный Bot API Server через Mini App вживую не проверялись; ограничение задаётся `TELEGRAM_MAX_UPLOAD_MB`/`TELEGRAM_MAX_SEND_MB`.
- Отмена реального FFmpeg-рендера через кнопку Mini App проверена автотестами и HTTP-тестом с блокирующим пайплайном; в живом UI-прогоне рендер занимает ~3 c.
- Quick tunnel даёт случайный адрес и не предназначен для постоянного хостинга; для постоянного URL нужен свой домен/прокси.

## 8. Диагностика

| Симптом | Что делать |
|---|---|
| В Telegram нет кнопки Mini App | Задан ли `MINIAPP_PUBLIC_URL` с `https://`? Перезапустите `cli.py miniapp` и проверьте лог «Публичный адрес Mini App…» |
| `Не удалось войти` / `401` | Откройте приложение заново из Telegram (истёк `auth_date` или `initData` не передан). Проверьте `MINIAPP_INIT_DATA_MAX_AGE_SECONDS` |
| `MiniAppConfigError: TELEGRAM_BOT_TOKEN не задан` | Создайте `.env` из `.env.example`, укажите токен |
| `MINIAPP_PUBLIC_URL должен быть публичным HTTPS-адресом` | Укажите `https://…`, а не `http://…` |
| `Не удалось запустить HTTP-сервер …: адрес уже используется` | Порт `MINIAPP_PORT` занят другим процессом — остановите его или смените порт |
| Пустой экран / старая версия интерфейса | Обновите страницу; статика отдаётся с `no-cache`, но WebView Telegram может кэшировать — закройте и откройте Mini App заново |
| `413 Файл слишком большой` | Файл больше `TELEGRAM_MAX_UPLOAD_MB` (по умолчанию 20 МБ); для больших файлов нужен локальный Bot API Server и увеличенные лимиты |
| `409 У вас уже есть активная задача` | Дождитесь завершения или отмените текущий монтаж (в Mini App или `/cancel` в боте) |
| Видео не проигрывается в `<video>` | Проверьте, что туннель проксирует весь домен и `/api/jobs/…/video`; файл — H.264 + AAC |
| `404 Задача не найдена` после перезапуска | Реестр задач в памяти; перезапустите монтаж (исходники и результаты остаются на диске) |
| Кнопка меню в Telegram обновилась не сразу | Telegram применяет `setChatMenuButton` с задержкой (наблюдалось от секунд до минут); подождите и проверьте `getChatMenuButton` |

## 9. Проверка (реально выполнено)

- `python cli.py miniapp --dry-run` с реальным `.env` → код выхода 0, токен в выводе отсутствует.
- `python -m compileall -q fragflow cli.py` → код выхода 0.
- `python -m pytest -q` → **43 passed** (unit + integration, включая `test_miniapp_auth.py`, `test_miniapp_server.py`, `test_landing.py`).
- **Локальный HTTP E2E** (`python cli.py miniapp`, реальный токен из `.env`, `initData` с настоящей HMAC-подписью, пользователь 555001, `send_to_chat=false`): создание черновика → PATCH параметров → загрузка 3 клипов и WAV-музыки → `POST /api/drafts/{id}/start` → опрос этапов → задача `j2612221728058136`. Результат `storage_data/jobs/j2612221728058136/result.mp4`: 12.0 c, 720×1280, 30 fps, H.264 + AAC, 328 018 байт, предупреждение о сокращении длительности (3 клипа по 6 c); `GET /api/jobs/{id}/video?init_data=…` → `200`, запрос `Range: bytes=0-1023` → `206`; `ffprobe` подтвердил потоки; в логе сервера токена нет.
- **UI smoke в headless Chrome** (CDP, dev-режим, отдельное хранилище `tmp/ui_smoke`, фейковый бот): полный проход «Параметры → Клипы (3 файла через настоящий `<input type=file>`) → Музыка → Подтверждение → выключить автоотправку → Запуск → прогресс → Результат»; `<video>`: `readyState=4`, 720×1280, длительность 12 c, источник `…/video?dev_user=…`; статистика и предупреждение отображены; ручная кнопка «Отправить в чат» сработала; «Создать ещё» вернула на экран параметров; ошибок JS нет. По ходу найдены и исправлены: неверная проверка экрана `clips` в `app.js`, перекрытие атрибута `hidden` у `.alert`, кэширование статики браузером (добавлен `Cache-Control: no-cache`), отсутствие favicon.
- **Bot API (реальный бот `@fragflow_ai_bot`)**: запуск `python cli.py miniapp --public-url https://<туннель>` → `getChatMenuButton` вернул `{"type": "web_app", "text": "FRAGFLOW AI", "web_app": {"url": "https://<туннель>/"}}`, `getMyCommands` содержит `new, app, status, cancel, help`. После запуска без `MINIAPP_PUBLIC_URL` кнопка меню вернулась к обычному состоянию (`{"type": "commands"}`). Telegram применяет смену кнопки меню с задержкой (наблюдалось от нескольких секунд до минут) — это особенность Bot API, а не приложения; в коде без публичного URL теперь явно ставится `MenuButtonCommands`.
- **Что не проверено:** открытие Mini App в реальном клиенте Telegram (нужен вход в аккаунт Telegram) и публичный HTTPS-туннель: в сети разработки не удалось получить публично доступный адрес — `cloudflared` quick tunnel создавал туннель и регистрировал соединение, но его hostname не резолвился публично (DNS `NXDOMAIN` / Cloudflare error 1016), а `localhost.run`, `serveo.net` и `pinggy.io` не дали рабочего HTTPS-адреса (таймаут/сброс соединения). Для проверки из Telegram поднимите рабочий туннель/reverse proxy с публичным HTTPS, укажите его в `MINIAPP_PUBLIC_URL` и перезапустите `cli.py miniapp`. Меню бота после проверок возвращено в обычное состояние (`commands`), нерабочий URL в нём не остался.
