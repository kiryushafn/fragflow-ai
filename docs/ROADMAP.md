# Roadmap

## Phase 0 — Аудит и подготовка (завершено)
- [x] Проверка окружения (Python/FFmpeg/NVENC/GPU)
- [x] Базовая структура проекта
- [x] Конфигурация/логирование/ошибки
- [x] Документация и PROGRESS

## Phase 1 — Базовый Video Engine (завершено)
- [x] Чтение метаданных (ffprobe)
- [x] Загрузка/валидация клипов
- [x] Генерация синтетических тестовых медиа
- [x] Базовая склейка + музыка + экспорт MP4
- [x] CLI команды `check-system`, `probe`, `render`, `make-test-media`
- [x] Реальный тестовый рендер и проверка артефакта
- [x] Базовые тесты

## Phase 2 — Автоматический монтаж (завершено)
- [x] Универсальный анализ клипа: движение, optical flow, центр, вспышки, звук
- [x] Детекция `action_peak`/`movement_peak` + confidence/intensity/position
- [x] Анализ музыки: BPM, биты, downbeats, onsets, энергия, секции, окно
- [x] Timeline Planner (JSON): выбор событий, beat-snap, seed, auto/preserve
- [x] Рендер таймлайна (trim/concat/музыка/микс)
- [x] Артефакты анализа и SVG-диаграмма отладки
- [x] Тесты синхронизации, BPM, событий, рендера
- [x] Проверен реальный рендер (libx264 и NVENC)

## Telegram-бот — MVP (сделано; Phase 7 частично)
- [x] aiogram 3, long polling, конфиг и понятная ошибка без токена (`cli.py bot`, `bot --dry-run`, `python -m fragflow.bot`)
- [x] FSM-мастер: игра → стиль → длительность → формат → клипы → музыка → подтверждение
- [x] Загрузка клипов (видео/анимации/документы) и музыки, проверка через ffprobe, лимиты размера/количества/длительности
- [x] Очередь задач (`asyncio.Queue` + потоки), `MAX_PARALLEL_RENDERS`, одна активная задача на пользователя
- [x] Прогресс в сообщении (троттлинг 2 c), отмена (`/cancel`, кнопка), удаление частичного результата
- [x] Отправка MP4 (`send_video`, fallback `send_document`), проверка лимита отправки
- [x] Опциональный локальный Bot API Server (`TELEGRAM_API_SERVER`)
- [x] Автотесты без сети Telegram (30 passed), реальный пайплайн `run_auto_montage` в тестах
- [x] Проверка с реальным токеном (long polling, `getFile`, загрузка клипов/музыки, рендер, отправка видео) — бот `@fragflow_ai_bot`; исправлена гонка параллельных загрузок
- [ ] Проверка больших файлов и локального Bot API Server (`TELEGRAM_API_SERVER`), отмена реального рендера вживую
- [ ] Webhook-режим, персистентное FSM-хранилище, TTL-очистка `storage_data`
- [ ] Применение стилей `clean`/`aggressive`/`smooth` к монтажу (после Phase 5)

## Telegram Mini App — MVP (сделано)
- [x] aiohttp-сервер в одном процессе с long polling (`python cli.py miniapp`, `--dry-run`, `--public-url`, `--dev`)
- [x] Авторизация по HMAC-SHA256 подписи Telegram WebApp `initData`; dev-режим только для loopback
- [x] Мастер: параметры → мультивыбор клипов и drag & drop с прогрессом → музыка → подтверждение → прогресс/отмена → результат
- [x] Встроенный `<video>` (Range), скачивание MP4, отправка в чат (`send_result_to_chat`), общее хранилище и общая очередь с ботом
- [x] Команда `/app` и кнопка меню WebApp при заданном `MINIAPP_PUBLIC_URL`; без URL — кнопка со списком команд
- [x] Автотесты (`test_miniapp_auth.py`, `test_miniapp_server.py`, тесты UI/рантайма бота), локальный HTTP E2E и headless-Chrome UI smoke
- [x] Зарегистрированы команда `/app` и кнопка меню WebApp через реальный Bot API `@fragflow_ai_bot`
- [ ] Открытие Mini App в реальном клиенте Telegram через публичный HTTPS-туннель (в сети разработки публичный туннель не заработал)
- [ ] Постоянный HTTPS-хостинг, персистентные черновики/задачи и FSM (Redis/SQLite), TTL-очистка `storage_data/jobs`

## Лендинг — подготовлен
- [x] Статичная страница `site/` (HTML/CSS/JS без сборщика, CDN и аналитики): возможности, пайплайн, Mini App, ограничения, FAQ
- [x] Workflow `.github/workflows/pages.yml` для GitHub Pages и тесты `tests/unit/test_landing.py`
- [x] Проверка вёрстки в headless Chrome (desktop/mobile), ошибок JS нет
- [ ] Публикация на GitHub Pages (нужны git, аккаунт GitHub и репозиторий — см. `docs/LANDING.md`)

## Phase 3 — Speed Ramp (следующее)
- [ ] Кривые скорости (linear/smoothstep/bezier/ease)
- [ ] Time remap с интегрированием скорости
- [ ] Pre-impact slowdown / post-impact acceleration
- [ ] Привязка события к удару с учётом кривой
- [ ] Выборочная интерполяция кадров
- [ ] Тесты точности попадания в кадр

## Phase 4 — GPU Effects Engine
- [ ] ModernGL контекст/шейдеры/пулы текстур и framebuffer
- [ ] Базовые эффекты (zoom/shake/blur/rgb split/flash/glow/radial blur/chromatic aberration/vignette)
- [ ] CPU fallback
- [ ] Проверка на RTX 3060

## Phase 5 — Стили и переходы
- [ ] Пресеты Clean/Aggressive/Smooth Velocity и остальные
- [ ] Переходы, цветокоррекция, Effect Budget, вариативность

## Phase 6+ — Аудиодизайн, детекторы игр, production
(см. PROJECT_BRIEF.md; Telegram-бот MVP и Mini App MVP уже реализованы — см. разделы выше, `docs/BOT.md` и `docs/MINIAPP.md`)
