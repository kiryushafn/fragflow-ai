# FRAGFLOW AI

FRAGFLOW AI — сервис/движок для автоматического создания игровых фраг-мувиков и динамичных видеоэдитов из заранее отобранных клипов.

Текущий статус: **Phase 2 MVP (автоматический музыкальный монтаж) + Telegram-бот + Telegram Mini App**. Работает локальный CLI, ядро монтажа без Telegram, Telegram-бот на aiogram 3 (long polling) и веб-интерфейс Mini App на aiohttp (в том же процессе, что и бот). Платные API не используются.

## Что уже работает
- Проверка окружения (`cli.py check-system`)
- Чтение метаданных через `ffprobe`
- Генерация синтетических тестовых клипов и музыки для воспроизводимых тестов
- Универсальный анализ клипов (движение, optical flow, центральная область, вспышки, звук RMS/onset) и детекция `action_peak` / `movement_peak` (честная эвристика, не kill/headshot)
- Анализ музыки: BPM, сетка битов, downbeats, onsets, энергия, секции (intro/build/drop/breakdown/groove/outro), выбор лучшего окна трека
- Timeline Planner: выбор событий, привязка к битам, JSON-таймлайн с сегментами, seed-воспроизводимость, режимы порядка `auto`/`preserve`
- Рендер таймлайна: нарезка выбранных фрагментов, склейка, музыка, аудиомикс, экспорт MP4 (H.264 + AAC), опционально NVENC
- Сохранение артефактов анализа: `video_analysis.json`, `music_analysis.json`, `events.json`, `timeline.json`, `project.json`, `render_report.json`
- SVG-диаграмма отладки (`cli.py debug-plot`)
- Базовый рендер (`--engine basic`) как простой fallback
- **Telegram-бот** (`fragflow/bot/`, aiogram 3, long polling): мастер «игра → стиль → длительность → формат → клипы → музыка → подтверждение», загрузка видео/музыки, очередь задач с ограничением параллельных рендеров, прогресс в сообщении, отмена (`/cancel` и кнопка), отправка готового MP4 (с fallback на документ), команды `/start`, `/new`, `/app`, `/status`, `/help`. Подробности — в [`docs/BOT.md`](docs/BOT.md)
- **Telegram Mini App** (`fragflow/miniapp/`, aiohttp + vanilla JS): мастер из 4 шагов внутри Telegram, мультивыбор клипов и drag & drop с прогрессом загрузки, необязательная музыка, прогресс монтажа, отмена, встроенный `<video>`, скачивание MP4 и отправка в чат. Авторизация — проверка подписи Telegram WebApp `initData` (HMAC-SHA256); используется общее хранилище и общая очередь задач с ботом; есть dev-режим только для localhost. Подробности — в [`docs/MINIAPP.md`](docs/MINIAPP.md)
- **Лендинг** (`site/`, статичный HTML/CSS/JS без сборщика и внешних зависимостей): описание проекта, пайплайна, Mini App, честный блок ограничений и FAQ; готов к публикации на GitHub Pages через `.github/workflows/pages.yml` (см. [`docs/LANDING.md`](docs/LANDING.md))
- Общий пайплайн `run_auto_montage` (`fragflow/engine/pipeline.py`) для CLI, бота и Mini App
- Тесты (`pytest`): unit + integration (43 теста)

## Требования
- Python 3.11+ (проверено на 3.14)
- FFmpeg/FFprobe в `PATH`
- (Опционально) NVIDIA GPU + NVENC для аппаратного кодирования

## Быстрый запуск (Windows, PowerShell)
```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[bot,miniapp]"
python -m pip install pytest

python cli.py check-system
python cli.py make-test-media

# Автоматический музыкальный монтаж (Phase 2)
python cli.py render `
  --input ./assets/test_media/clips `
  --music ./assets/test_media/music/test_track.wav `
  --game cs2 --style clean --duration 12 --format 16:9 `
  --resolution 1280x720 --fps 30 --seed 42 `
  --output ./output/auto_demo.mp4

# Диаграмма отладки
python cli.py debug-plot --artifacts-dir ./output/auto_demo_artifacts --output ./output/debug_timeline.svg

# Telegram-бот: скопируйте .env.example в .env и укажите TELEGRAM_BOT_TOKEN
python cli.py bot --dry-run   # проверка конфигурации без сети
python cli.py bot             # запуск long polling (остановка Ctrl+C)

# Telegram Mini App: бот (polling) + встроенный HTTP-сервер на 127.0.0.1:8088
python cli.py miniapp --dry-run
python cli.py miniapp         # для Telegram задайте MINIAPP_PUBLIC_URL с https:// (туннель)
# локальная отладка без Telegram: python cli.py miniapp --dev -> http://127.0.0.1:8088/?dev_user=1001

python -m pytest -q
```

## Быстрый запуск (Linux)
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[bot,miniapp]"
python -m pip install pytest

python cli.py check-system
python cli.py make-test-media
python cli.py render \
  --input ./assets/test_media/clips \
  --music ./assets/test_media/music/test_track.wav \
  --game cs2 --style clean --duration 12 --format 16:9 \
  --resolution 1280x720 --fps 30 --seed 42 \
  --output ./output/auto_demo.mp4
python cli.py debug-plot --artifacts-dir ./output/auto_demo_artifacts --output ./output/debug_timeline.svg
python cli.py bot --dry-run   # после настройки .env с TELEGRAM_BOT_TOKEN
python cli.py bot
python cli.py miniapp --dry-run
python cli.py miniapp         # бот + HTTP-сервер Mini App
python -m pytest -q
```

## Основные команды CLI
```text
python cli.py check-system
python cli.py probe --input clip.mp4
python cli.py analyze-video --input clip.mp4
python cli.py analyze-music --input track.wav --duration 30
python cli.py create-timeline --input ./clips --music ./track.wav --duration 30 --output ./output/timeline.json
python cli.py render-timeline --input ./output/timeline.json --output ./output/result.mp4
python cli.py render --input ./clips --music ./track.wav --duration 30 --output ./output/result.mp4
python cli.py debug-plot --artifacts-dir ./output/result_artifacts --output ./output/debug.svg
python cli.py bot --dry-run
python cli.py bot
python cli.py miniapp --dry-run
python cli.py miniapp [--host 127.0.0.1] [--port 8088] [--public-url https://…] [--dev]
python -m fragflow.bot
python -m fragflow.miniapp
python cli.py make-test-media
```

`render` по умолчанию использует `--engine auto` (анализ + beat-sync). Для простой склейки без анализа: `--engine basic`.
Порядок клипов: `--order auto` (по значимости событий) или `--order preserve` (порядок загрузки).

Telegram-бот без токена завершается с понятной ошибкой (`TELEGRAM_BOT_TOKEN не задан`). Токен задаётся в `.env` (см. `.env.example`); подробная инструкция, лимиты и диагностика — в [`docs/BOT.md`](docs/BOT.md).

Mini App: `python cli.py miniapp` запускает бота и HTTP-сервер одновременно. Чтобы открыть приложение из Telegram, нужен публичный HTTPS-адрес (например, туннель `cloudflared tunnel --url http://127.0.0.1:8088`), который указывается в `MINIAPP_PUBLIC_URL` или `--public-url`: тогда бот добавляет кнопку меню и команду `/app`. Подробная инструкция, API, безопасность и ограничения — в [`docs/MINIAPP.md`](docs/MINIAPP.md).

Лендинг: `python -m http.server 8090 --bind 127.0.0.1 --directory site` → `http://127.0.0.1:8090/`. Публикация на GitHub Pages — через готовый workflow `.github/workflows/pages.yml` (шаги и ограничения — в [`docs/LANDING.md`](docs/LANDING.md)).

## Структура
- `fragflow/engine/analysis/` — универсальный анализ клипов
- `fragflow/engine/events/` — модель `GameEvent`
- `fragflow/engine/games/` — `BaseGameDetector`, generic-детектор, реестр игр (специализированные детекторы — Phase 8)
- `fragflow/engine/music/` — анализ музыки
- `fragflow/engine/timeline/` — модели таймлайна, planner, валидация
- `fragflow/engine/rendering/` — базовый рендер и рендер таймлайна
- `fragflow/engine/quality/` — SVG-диаграммы отладки
- `fragflow/engine/pipeline.py` — общий пайплайн автомонтажа (анализ → таймлайн → рендер → артефакты)
- `fragflow/bot/` — Telegram-бот (aiogram 3): `runtime.py` (запуск/конфиг/кнопка меню), `handlers.py` (команды, мастер, загрузки), `jobs.py` (очередь, прогресс, отмена, отправка; общий менеджер для бота и Mini App), `storage.py`, `texts.py`, `keyboards.py`, `constants.py`, `states.py`
- `fragflow/miniapp/` — Telegram Mini App: `auth.py` (проверка `initData`), `drafts.py` (черновики и загрузки), `server.py` (aiohttp API и статика), `runner.py` (запуск с polling), `static/` (`index.html`, `styles.css`, `app.js`, `favicon.svg`)
- `site/` — статичный лендинг (`index.html`, `styles.css`, `app.js`, `favicon.svg`, `.nojekyll`)
- `.github/workflows/pages.yml` — деплой лендинга на GitHub Pages
- `api/`, `workers/`, `database/`, `storage/` — зарезервированы под следующие фазы
- `scripts/` — проверка системы, генерация тестовых данных
- `tests/` — unit/integration тесты
- `docs/` — документация (`BOT.md` — руководство по боту, `MINIAPP.md` — руководство по Mini App, `LANDING.md` — лендинг и публикация на GitHub Pages)

## Примечания и ограничения
- Специализированных нейросетей/детекторов игр пока нет: для всех игр используется универсальный fallback. События `kill`/`headshot` не выдумываются.
- Стили `clean`/`aggressive`/`smooth` в боте пока только сохраняются в параметрах и не влияют на визуальный монтаж.
- Telegram-бот поддерживает только long polling (webhook не реализован) и хранит FSM в памяти; базовый сценарий (мастер, загрузка 3 клипов и музыки, рендер, отправка видео) проверен вживую с ботом `@fragflow_ai_bot` (токен в `.env`). Большие файлы (>20 МБ загрузка / >50 МБ отправка), отмена во время реального рендера и локальный Bot API Server вживую не проверялись.
- Telegram Mini App требует публичный HTTPS-адрес (туннель) и запускается командой `python cli.py miniapp`; реестры черновиков и задач хранятся в памяти процесса, поэтому после перезапуска история задач через API недоступна, а незавершённые черновики удаляются по TTL. Для локальной отладки без Telegram есть dev-режим (`--dev`), работающий только с localhost. Подробности и честный список ограничений — в [`docs/MINIAPP.md`](docs/MINIAPP.md). Открытие Mini App в реальном клиенте Telegram и публичный HTTPS-туннель в сети разработки вживую не проверены (локальный HTTP E2E, headless-Chrome UI smoke и регистрация кнопки меню через Bot API — проверены).
- Speed Ramp, GPU-эффекты, переходы, цветокоррекция, SFX — следующие фазы (см. `docs/ROADMAP.md`).
- Секреты (токены) хранить только в `.env`.
