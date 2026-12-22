# Разработка

## Окружение
- Python 3.11+ (проверено на 3.14.6)
- FFmpeg/FFprobe в PATH
- Windows (основная разработка), Linux поддерживается

## Установка
```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[bot,miniapp]"
python -m pip install pytest
```

## Полезные команды
```powershell
python cli.py check-system
python cli.py make-test-media

# Анализ по отдельности
python cli.py analyze-video --input ./assets/test_media/clips/clip_01.mp4 --output ./output/clip.json
python cli.py analyze-music --input ./assets/test_media/music/test_track.wav --duration 12 --output ./output/music.json

# Таймлайн отдельно от рендера
python cli.py create-timeline --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --duration 12 --output ./output/timeline.json
python cli.py render-timeline --input ./output/timeline.json --output ./output/result.mp4

# Полный автоматический цикл
python cli.py render --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --duration 12 --resolution 1280x720 --fps 30 --seed 42 --output ./output/auto_demo.mp4
python cli.py debug-plot --artifacts-dir ./output/auto_demo_artifacts --output ./output/debug.svg

# Telegram-бот (токен — в .env, см. .env.example и docs/BOT.md)
python cli.py bot --dry-run
python cli.py bot
python -m fragflow.bot

# Telegram Mini App (бот + HTTP-сервер, см. docs/MINIAPP.md)
python cli.py miniapp --dry-run
python cli.py miniapp [--public-url https://…] [--dev]

# Лендинг локально (см. docs/LANDING.md)
python -m http.server 8090 --bind 127.0.0.1 --directory site

python -m pytest -q
```

## Тесты
- `tests/unit/` — анализ клипов/музыки, планировщик, SVG, хранилище бота, UI-тексты/клавиатуры, менеджер задач, конфиг/Dispatcher, сценарий мастера, маршрутизация aiogram через `feed_update` с фейковой сессией; проверка подписи `initData` (`test_miniapp_auth.py`), HTTP API Mini App через aiohttp-тестовый клиент (`test_miniapp_server.py`), лендинг (`test_landing.py`).
- `tests/integration/` — базовый рендер, рендер таймлайна, полный пайплайн `run_auto_montage` (реальный FFmpeg/libx264, артефакты, прогресс, отмена).
- Тесты бота и Mini App не обращаются к Telegram и не требуют токена: используются фейковая сессия aiogram, фейковый `download`, подменённый пайплайн, а для Mini App — настоящая HMAC-подпись `initData`, посчитанная от тестового токена. Вживую проверены: бот `@fragflow_ai_bot` (сценарий мастера, рендер, отправка видео), Mini App по локальному HTTP с реальной подписью `initData`, UI Mini App в headless Chrome (dev-режим) и регистрация кнопки меню/команд через Bot API. Открытие Mini App в реальном клиенте Telegram через публичный HTTPS-туннель в сети разработки не проверено (туннели не дали публично доступного адреса); большие файлы и отмена реального рендера вживую пока не проверялись.
- UI-проверки Mini App и лендинга в headless Chrome (CDP) выполняются отдельными временными скриптами и в `pytest` не входят (нужен Chrome); в автотестах — только `test_landing.py` (структура и ссылки) и серверные тесты Mini App.

## Принципы
- Ядро монтажа (`fragflow/engine`) не зависит от Telegram.
- Внешние команды (ffmpeg) — только через список аргументов, без shell.
- Все лимиты/пути — через конфиг (`.env` / `core/config.py`).
- Универсальная эвристика не маскируется под точное распознавание kill/headshot.
- Перед заявлением о готовности — реальный запуск и тест.
