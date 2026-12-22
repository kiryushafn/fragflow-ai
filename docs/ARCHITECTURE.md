# Архитектура FRAGFLOW AI (MVP, Phase 2 + Telegram-бот + Telegram Mini App)

## Цель
Сервис автоматически собирает из загруженных игровых клипов короткий динамичный ролик (до 90 сек), синхронизированный с музыкой. Ядро монтажа не зависит от Telegram.

## Реализованные компоненты
- `fragflow/core/` — конфигурация, логирование, ошибки.
- `fragflow/engine/media/` — FFmpeg/FFprobe обёртки, метаданные, декодирование аудио, загрузка клипов.
- `fragflow/engine/analysis/` — универсальный анализ клипа (два этапа: быстрый скан + уточнение пиков).
- `fragflow/engine/events/` — `GameEvent` и типы событий.
- `fragflow/engine/games/` — `BaseGameDetector`, `GenericGameDetector` (fallback), реестр игр.
- `fragflow/engine/music/` — BPM, биты, downbeats, onsets, энергия, секции, выбор окна.
- `fragflow/engine/timeline/` — JSON-модель таймлайна, planner, валидация.
- `fragflow/engine/rendering/` — базовый рендер и рендер таймлайна.
- `fragflow/engine/encoding/` — выбор энкодера (NVENC/libx264).
- `fragflow/engine/quality/` — SVG-диаграммы отладки.
- `fragflow/engine/pipeline.py` — общий пайплайн автомонтажа `run_auto_montage` (`MontageRequest`): анализ → музыка → таймлайн → артефакты → рендер → отчёт; прогресс и отмена.
- `fragflow/bot/` — Telegram-бот (aiogram 3, long polling):
  - `runtime.py` — проверка конфигурации, создание `Bot`/`Dispatcher`, запуск polling, `configure_bot_ui` (команды бота и кнопка меню WebApp при настроенном `MINIAPP_PUBLIC_URL`);
  - `handlers.py` — команды (`/start`, `/new`, `/app`, `/status`, `/cancel`, `/help`), callback-кнопки, FSM-мастер, загрузка клипов и музыки;
  - `jobs.py` — `BotRenderManager`: очередь задач, воркеры в потоках, прогресс, отмена, отправка результата (`send_result_to_chat` — в т.ч. по запросу Mini App); один менеджер используется ботом и Mini App;
  - `storage.py` — черновики и папки задач на диске;
  - `texts.py`, `keyboards.py`, `constants.py`, `states.py` — русские тексты, inline-клавиатуры, константы и состояния FSM.
- `fragflow/miniapp/` — Telegram Mini App (aiohttp.web + vanilla JS):
  - `auth.py` — проверка подписи Telegram WebApp `initData` (HMAC-SHA256, `auth_date`, пользователь);
  - `drafts.py` — `DraftManager`: черновики в `storage_data/drafts/`, потоковая загрузка клипов/музыки с проверкой `ffprobe`, TTL-очистка, `start()` → `manager.submit(...)`;
  - `server.py` — `create_app`: middlewares (ошибки, авторизация), REST API `/api/*`, раздача статики, `FileResponse` для MP4 (Range), фоновая очистка;
  - `runner.py` — `check_miniapp_config`, `run_miniapp`: HTTP-сервер и polling бота в одном процессе;
  - `static/` — `index.html`, `styles.css`, `app.js`, `favicon.svg` (без сборщика и внешних библиотек, кроме `telegram-web-app.js`).
- `scripts/` — проверка системы, генерация синтетических медиа.
- `cli.py` — локальный интерфейс, включая `bot`, `bot --dry-run`, `miniapp`, `miniapp --dry-run`; `render --engine auto` вызывает общий `run_auto_montage`.
- `site/` — статичный лендинг (HTML/CSS/JS без сборщика, CDN и аналитики); `.github/workflows/pages.yml` публикует `site/` на GitHub Pages (см. `docs/LANDING.md`).

## Поток данных (Phase 2, `render --engine auto`)
1. Вход: клипы + опционально музыка.
2. `ffprobe` -> метаданные клипов.
3. Анализ клипов:
   - быстрый проход (уменьшенный кадр, ~12 fps): frame diff, optical flow, центр, вспышки, яркость;
   - аудио: RMS и onset-конверт;
   - взвешенная нормализация сигналов, сглаживание, пики с минимальной дистанцией;
   - второй этап: покадровое уточнение топ-3 пиков в окне ±0.45 c;
   - результат: `GameEvent` (`action_peak`/`movement_peak`), главный момент, рекомендуемые границы, точки замедления.
4. Анализ музыки (NumPy):
   - STFT, spectral flux, low-band flux, RMS;
   - BPM через автокорреляцию onset-конверта;
   - фаза beat-grid, силы и типы битов, downbeats;
   - эвристические секции (intro/build/drop/breakdown/groove/outro);
   - выбор лучшего окна под целевую длительность.
5. Timeline Planner:
   - кандидаты: по одному главному событию на клип + дополнительные;
   - сортировка `auto` (значимость + seed-jitter) или `preserve`;
   - выбор окна музыки, числа сегментов, границ и целевых битов;
   - привязка события к биту, расчёт `source_in/out` с проверкой границ;
   - валидация непрерывности/длительности/синхронизации.
6. Рендер таймлайна:
   - FFmpeg `filter_complex`: split/asplit входов, trim, scale/pad, fps, concat;
   - музыка: trim выбранного окна, fade-out, микс с игровым звуком, limiter;
   - экспорт MP4 (H.264 + AAC), JSON-отчёт.
7. Артефакты: `video_analysis.json`, `music_analysis.json`, `events.json`, `timeline.json`, `project.json`, `render_report.json`.

## Telegram-бот (надстройка над пайплайном)
```text
Telegram (long polling, aiogram 3)
        │  update: команда / callback / video / audio / document
        ▼
Dispatcher ──► handlers.py (Router, FSM MemoryStorage)
        │         мастер: игра → стиль → длительность → формат → клипы → музыка → подтверждение
        │         файлы скачиваются в storage_data/drafts/<user_id>/<draft_id>/
        │         проверка через load_clips / probe_media
        ▼
BotRenderManager.submit(...)
        │  prepare_job_sources: drafts/… → jobs/<job_id>/source/
        │  asyncio.Queue → воркеры (MAX_PARALLEL_RENDERS)
        ▼
asyncio.to_thread(run_auto_montage, request, jobs/<job_id>)
        │  progress_callback → call_soon_threadsafe → edit_message_text (не чаще 2 c)
        │  cancel_event (threading.Event) → остановка FFmpeg, удаление частичного result.mp4
        ▼
jobs/<job_id>/result.mp4 ──► send_video (fallback send_document) с подписью и кнопками
```

- Ядро монтажа ничего не знает о Telegram: бот вызывает `MontageRequest` + `run_auto_montage`.
- Один активный монтаж на пользователя; остальные задачи ждут в очереди (разные пользователи — параллельно в пределах `MAX_PARALLEL_RENDERS`).
- `Router` создаётся фабрикой `build_router()` на каждый `Dispatcher`, чтобы тесты могли собирать несколько экземпляров.
- Сообщение-статус (подтверждение мастера) превращается в сообщение прогресса и затем в сообщение об успехе/ошибке/отмене.

## Telegram Mini App (веб-интерфейс над тем же ботом и пайплайном)
```text
Telegram WebView
        │  HTTPS (туннель cloudflared / reverse proxy)
        ▼
aiohttp.web (fragflow/miniapp/server.py) ── static/: index.html, styles.css, app.js
        │  errors_middleware → auth_middleware
        │  initData (X-Telegram-Init-Data / Authorization: tma / ?init_data=) → HMAC-SHA256
        │  DraftManager (in-memory реестр + storage_data/drafts/<user_id>/<draft_id>/)
        │  загрузка multipart потоком → ffprobe → лимиты → клипы/музыка
        ▼
POST /api/drafts/{id}/start → prepare_job_sources (drafts/… → jobs/<job_id>/source/)
        ▼
BotRenderManager.submit(user_id, chat_id=user_id, status_message_id=None, send_to_chat=…)
        │  общая очередь и воркеры с ботом
        ▼
run_auto_montage → jobs/<job_id>/result.mp4
        │  Mini App опрашивает GET /api/jobs/{id} (прогресс/статус)
        │  GET /api/jobs/{id}/video → FileResponse (Range) для <video> и скачивания
        │  POST /api/jobs/{id}/send → send_result_to_chat (если автоотправка выключена/не удалась)
        ▼
если send_to_chat=true, бот сам присылает видео в чат через send_video (fallback send_document)
```

- `python cli.py miniapp` поднимает HTTP-сервер и long polling в одном процессе (`runner.py`).
- Авторизация — только по подписи `initData`; dev-режим (`--dev`/`MINIAPP_DEV_MODE=true`) разрешает `X-Dev-User-Id`/`?dev_user=` только для loopback-соединений.
- Черновики: один активный на пользователя, TTL `MINIAPP_DRAFT_TTL_HOURS`, фоновая очистка каждые 10 минут. Задачи и черновики живут в памяти процесса (на диске остаются файлы); после перезапуска история через API недоступна.
- `<video>` не умеет отправлять заголовки, поэтому для медиа-URL `initData` передаётся query-параметром `init_data` (или `dev_user` в dev-режиме).
- Статика отдаётся с `Cache-Control: no-cache`; `index.html` — тоже `no-cache`.
- Подробное руководство и API — в [`MINIAPP.md`](MINIAPP.md).

## Принципы
- FFmpeg запускается через `subprocess` со списком аргументов (без `shell=True`).
- Ограничение длительности результата (<= 90 сек).
- Таймлайн хранится отдельно от рендера (можно перерендерить/изменить).
- Универсальная эвристика честно помечается; `kill`/`headshot` без специализированного детектора не присваиваются.
- Seed детерминирует монтажный план.
- Секреты (токен бота) — только в `.env`; токен не попадает в логи, диагностику, ответы API и статику Mini App.
- Загрузки из Telegram и Mini App проверяются по размеру, типу и содержимому; пути файлов — только относительные имена внутри папки черновика/задачи; владелец черновика/задачи проверяется на каждом запросе (чужие → `404`).

## Дальнейшие модули
- `engine/speed` — кривые скорости/time remap (Phase 3).
- `engine/effects`, `engine/shaders` — GPU-эффекты ModernGL/GLSL (Phase 4).
- `engine/transitions`, `engine/color`, `engine/audio`, `engine/typography` — Phase 5/6.
- `bot/` и `miniapp/` — развитие: webhook, персистентное хранилище черновиков/задач и FSM (Redis/SQLite), TTL-очистка `storage_data/jobs`, админ-статистика, постоянный HTTPS-хостинг вместо туннеля.
- `workers/` — вынос очереди в отдельный процесс/брокер при необходимости.
