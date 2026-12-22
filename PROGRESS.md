# PROGRESS — FRAGFLOW AI

## Текущий этап
Phase 2 завершён (автоматический музыкальный монтаж). Реализованы Telegram-бот (MVP) и Telegram Mini App (MVP): общий движок `run_auto_montage`, общее хранилище и очередь задач, авторизация Mini App по подписи Telegram WebApp `initData`. Бот проверен вживую с реальным токеном от @BotFather; Mini App проверен локальным HTTP E2E с реальной подписью, UI smoke в headless Chrome и регистрацией кнопки меню/команд через Bot API. Подготовлен статичный лендинг (`site/`) и workflow GitHub Pages (сама публикация не выполнена — нет git/аккаунта GitHub в окружении). Следующий — Phase 3 (Speed Ramp).

## Итерация 1 — Phase 0 / Phase 1
### Реализовано
- Проверка окружения, структура проекта, конфиг/логи/ошибки.
- Базовый Video Engine: ffprobe-метаданные, загрузка клипов, базовая склейка + музыка, экспорт MP4.
- CLI: `check-system`, `probe`, `render`, `make-test-media`.
- Генератор синтетических клипов/музыки, базовые тесты.
- Выполнен первый реальный рендер `output/demo.mp4` (12 c, 1280x720, 30 fps, H.264+AAC).

### Результаты
- `pytest`: 3 passed (на момент итерации 1).

---

## Итерация 2 — Phase 2 (автоматический музыкальный монтаж)

### Что реализовано
1. **Универсальный анализ клипов** (`fragflow/engine/analysis/analyzer.py`):
   - быстрый проход по уменьшенным кадрам: frame difference, optical flow (Farneback), движение в центральной области, вспышки/яркость;
   - аудио: RMS и onset-конверт (через декодирование FFmpeg в float32 без временных файлов);
   - нормализация сигналов, сглаживание, пики с минимальной дистанцией;
   - второй этап: покадровое уточнение топ-3 пиков в окне ±0.45 c;
   - события `action_peak`/`movement_peak`/`unknown` с confidence/intensity/position/metadata;
   - главный момент, рекомендуемые границы, точки замедления.
2. **Модель событий** (`fragflow/engine/events/models.py`): `GameEvent` + JSON-сериализация.
3. **Игровые детекторы**:
   - `BaseGameDetector` (интерфейс из ТЗ);
   - `GenericGameDetector` с конфигом `config.yaml`;
   - реестр игр (`cs2`, `valorant`, `dota2`, `fortnite`, `pubg`, `pubg_mobile`, `minecraft`, `standoff2`, `generic`) + алиасы;
   - специализированных детекторов пока нет — все игры используют честный универсальный fallback; `detect_kills()` возвращает `[]`.
4. **Music Analysis Engine** (`fragflow/engine/music/analyzer.py`, NumPy):
   - STFT, spectral flux, low-band flux, RMS;
   - BPM через автокорреляцию onset-конверта (параболическая интерполяция);
   - сетка битов (поиск фазы), силы и типы `minor/normal/strong/impact/drop`;
   - downbeats, onsets, энергия, эвристические секции `intro/build/drop/breakdown/groove/outro`;
   - fallback на onset-сетку при низкой уверенности BPM;
   - `choose_music_window` — выбор лучшего окна трека под целевую длительность.
5. **Timeline Planner** (`fragflow/engine/timeline/`):
   - модель `Timeline`/`TimelineSegment`, JSON, валидатор непрерывности/границ/длительности;
   - выбор кандидатов (главное событие на клип + дополнительные), порядок `auto`/`preserve`, seed-jitter;
   - выбор окна музыки, числа сегментов, границ и привязка событий к ближайшим битам;
   - расчёт `source_in/source_out`, `sync_error_seconds`;
   - ограничения длительности (<= 90 c), сегментов; предупреждения при сокращении длительности/неиспользованных клипах.
6. **Рендер таймлайна** (`fragflow/engine/rendering/timeline_render.py`):
   - FFmpeg `filter_complex`: split/asplit, trim, scale/pad, fps, concat;
   - музыка: trim выбранного окна, fade-out, микс с игровым звуком, limiter;
   - H.264 + AAC, опционально NVENC; JSON-отчёт.
   - Общий выбор энкодера вынесен в `engine/encoding/encoder.py`.
7. **CLI** (`cli.py`):
   - новые команды: `analyze-video`, `analyze-music`, `create-timeline`, `render-timeline`, `debug-plot`;
   - `render` теперь `--engine auto` (анализ + beat-sync) или `--engine basic`;
   - `--order auto|preserve`, `--artifacts-dir`;
   - сохранение артефактов: `video_analysis.json`, `music_analysis.json`, `events.json`, `timeline.json`, `render_report.json`.
8. **Визуальная отладка** (`fragflow/engine/quality/debug_plots.py`):
   - SVG-диаграмма: энергия/биты музыки, движение/звук по таймлайну, события и target beat, сегменты и кривые скорости (пока 1.0x).
9. **Тесты**:
   - `tests/conftest.py` — авто-генерация тестовых медиа при отсутствии;
   - `tests/unit/test_music_analysis.py` — BPM ~128, биты, downbeats, окно;
   - `tests/unit/test_clip_analysis.py` — пик ~3.2 c, отсутствие fake kill, реестр игр;
   - `tests/unit/test_timeline_planner.py` — валидность, sync error, seed-воспроизводимость, preserve, без музыки;
   - `tests/unit/test_debug_plots.py` — генерация SVG;
   - `tests/integration/test_timeline_render.py` — реальный рендер таймлайна в MP4.

### Созданные/изменённые файлы (итерация 2)
- `fragflow/engine/media/ffmpeg.py` — добавлен бинарный запуск команд.
- `fragflow/engine/media/audio.py` — декодирование аудио в mono float32.
- `fragflow/engine/events/{__init__,models}.py`
- `fragflow/engine/analysis/{__init__,analyzer}.py`
- `fragflow/engine/games/{__init__,base,registry}.py`, `games/generic/{__init__,detector}.py`, `games/generic/config.yaml`
- `fragflow/engine/music/{__init__,analyzer}.py`
- `fragflow/engine/timeline/{__init__,models,planner}.py`
- `fragflow/engine/encoding/{__init__,encoder}.py`
- `fragflow/engine/rendering/{__init__,basic,timeline_render}.py`
- `fragflow/engine/quality/{__init__,debug_plots}.py`
- `fragflow/core/exceptions.py` — добавлен `TimelineError`.
- `cli.py` — расширен командами Phase 2.
- `scripts/generate_test_media.py` — добавлен sys.path для прямого запуска.
- `tests/conftest.py`, `tests/unit/test_music_analysis.py`, `tests/unit/test_clip_analysis.py`, `tests/unit/test_timeline_planner.py`, `tests/unit/test_debug_plots.py`, `tests/integration/test_timeline_render.py`
- `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/DEVELOPMENT.md`, `PROGRESS.md`

### Проверки (реально выполнено)
- `python cli.py analyze-music --input ./assets/test_media/music/test_track.wav --duration 12 --output ./output/test_music.json` -> BPM=128.2, 42 бита, 9 секций; окно 6.02–18.02 c (drop).
- `python cli.py analyze-video --input ./assets/test_media/clips/clip_01.mp4 --output ./output/test_clip.json` -> главный пик 3.30 c (`action_peak`, confidence≈0.59).
- `python cli.py create-timeline --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --duration 12 --resolution 1280x720 --fps 30 --style clean --seed 42 --output ./output/timeline.json` -> 12.00 c, 3 сегмента, sync_error=0.0.
- `python cli.py render-timeline --input ./output/timeline.json --output ./output/timeline_demo.mp4 --use-nvenc off` -> валидный MP4 12.0 c, 1280x720, 30 fps, H.264+AAC.
- `python cli.py render-timeline --input ./output/timeline.json --output ./output/timeline_nvenc.mp4 --use-nvenc on` -> успешный рендер с NVENC.
- `python cli.py render --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --game cs2 --style clean --duration 12 --format 16:9 --resolution 1280x720 --fps 30 --seed 42 --use-nvenc off --output ./output/auto_demo.mp4` -> валидный MP4 12.0 c, артефакты в `output/auto_demo_artifacts/`.
- `python cli.py debug-plot --artifacts-dir ./output/auto_demo_artifacts --output ./output/debug_timeline.svg` -> SVG создан (~11 KB).
- `python -m pytest -q` -> **12 passed** (после добавления тестов Phase 2).

### Результаты тестирования
- `pytest -q`: 12 passed (unit: анализ музыки/клипа, планировщик, debug SVG; integration: basic render, timeline render).
- Реальные рендеры: libx264 и h264_nvenc (RTX 3060) выполнены успешно, выходные MP4 проверены через ffprobe.
- Точность синхронизации на синтетике: `max_sync_error_seconds = 0.0` при fps=30 (событие попадает в целевой бит в пределах кадра).

### Ограничения / что не проверено
- Стили (`clean`, `aggressive`, ...) пока не влияют на монтаж: параметр `style` только сохраняется в таймлайне. Пресеты/эффекты — Phase 5.
- Speed Ramp, эффекты, переходы, цветокоррекция, SFX, типографика, QC-пайплайн, Telegram-бот, очередь, БД — не реализованы (следующие фазы).
- Специализированные детекторы игр/нейросети отсутствуют; универсальная эвристика не распознаёт kill/headshot.
- Анализ VFR использует `CAP_PROP_POS_MSEC` с fallback на индекс/fps; полноценная работа с PTS через PyAV — позже.
- При нехватке событий/длины клипов таймлайн может быть короче запрошенной длительности (выдаётся предупреждение).
- Проверка на реальных игровых клипах не выполнялась (только синтетика).

### Следующий этап — Phase 3 (Speed Ramp)
1. `engine/speed/`: кривые (linear, smoothstep, smootherstep, cubic bezier, ease in/out/in-out), интегратор `source_time(t)`.
2. Пресеты speed ramp: pre-impact slowdown, post-impact acceleration, velocity edit, freeze frame.
3. Включить `speed_curve` в сегменты таймлайна; обновить рендер (time remap через FFmpeg `setpts` или покадровый рендер).
4. Точная привязка события к биту с учётом кривой; тест точности в пределах 1 выходного кадра.
5. Выборочная интерполяция (frame blending/optical flow) — по необходимости.
6. Обновить тесты, документацию, PROGRESS.

---

## Итерация 3 — Telegram-бот (MVP)

### Что реализовано
1. **Общий пайплайн автомонтажа** (`fragflow/engine/pipeline.py`):
   - `MontageRequest` и `run_auto_montage(request, work_dir, progress_callback, cancel_event)`;
   - этапы: анализ клипов → анализ музыки → планирование таймлайна → сохранение артефактов → рендер → отчёт;
   - прогресс `(fraction, stage)` от 0.0 до 1.0, проверка отмены между этапами, удаление частичного `result.mp4` и `result.report.json` при ошибке/отмене;
   - используется и CLI-командой `render --engine auto`, и ботом.
2. **Рендер таймлайна** (`fragflow/engine/rendering/timeline_render.py`):
   - прогресс FFmpeg через `-progress pipe:1` и `progress_callback(fraction, frames)`;
   - отмена через `threading.Event` с остановкой процесса FFmpeg;
   - параметр `game_audio_volume`.
3. **Telegram-бот** (`fragflow/bot/`, aiogram 3.31, long polling):
   - `runtime.py`: `check_bot_config` (без сети и без вывода токена), `create_bot` (HTML parse_mode, опциональный локальный Bot API Server), `build_dispatcher` (MemoryStorage, зависимости в workflow_data, запуск/остановка менеджера задач), `run_bot`; без токена — понятная русская ошибка;
   - `handlers.py`: `/start`, `/new`, `/help`, `/status`, `/cancel`; мастер игра → стиль → длительность (15/30/45/60/90 c) → формат (16:9, 9:16, 1:1, 4:5) → клипы → музыка → подтверждение; загрузка видео/анимаций/документов и аудио; проверка файлов через `load_clips`/`probe_media`; лимиты размера, количества клипов и длительности клипа; `build_router()` создаёт новый `Router` на каждый `Dispatcher`;
   - `jobs.py`: `BotRenderManager` — `asyncio.Queue` + воркеры на `asyncio.to_thread`, ограничение `MAX_PARALLEL_RENDERS`, одна активная задача на пользователя, отмена в очереди и во время рендера, прогресс с обновлением сообщения не чаще раза в 2 с, отправка `send_video` с fallback на `send_document`, проверка `TELEGRAM_MAX_SEND_MB`, уведомление об ошибке в сообщении-статусе;
   - `storage.py`: черновики в `storage_data/drafts/<user_id>/<draft_id>/`, перенос исходников в `storage_data/jobs/<job_id>/source/`, защита от path traversal;
   - `texts.py`, `keyboards.py`, `constants.py`, `states.py` — русский UI, inline-кнопки, FSM-состояния;
   - `__main__.py` — запуск через `python -m fragflow.bot`.
4. **CLI** (`cli.py`): `python cli.py bot [--dry-run] [--api-server URL]`.
5. **Конфиг и ядро**: новые настройки `TELEGRAM_MAX_UPLOAD_MB=20`, `TELEGRAM_MAX_SEND_MB=50`, `TELEGRAM_API_SERVER` в `.env.example` и `core/config.py`; `ClipAnalysis.from_dict`, `MusicMap.from_dict`, исключение `RenderCancelled`.
6. **Упаковка**: `pyproject.toml` — `[tool.setuptools.packages.find] include = ["fragflow*"]` (чтобы подпакеты попадали в установку), extras `bot = ["aiogram>=3.6"]`.
7. **Документация**: новый `docs/BOT.md`; обновлены `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/DEVELOPMENT.md`.

### Созданные/изменённые файлы (итерация 3)
- `fragflow/engine/pipeline.py` — новый общий пайплайн автомонтажа.
- `fragflow/engine/rendering/timeline_render.py` — прогресс и отмена рендера.
- `fragflow/engine/analysis/analyzer.py`, `fragflow/engine/music/analyzer.py` — `from_dict` для повторной загрузки артефактов.
- `fragflow/core/config.py`, `fragflow/core/exceptions.py`, `.env.example` — настройки Telegram, `RenderCancelled`.
- `fragflow/bot/{__init__,__main__,constants,states,keyboards,texts,storage,jobs,handlers,runtime}.py`
- `cli.py` — команда `bot`.
- `pyproject.toml` — поиск пакетов и extras `bot`.
- `tests/unit/test_bot_storage.py`, `test_bot_ui.py`, `test_bot_manager.py`, `test_bot_runtime.py`, `test_bot_handlers_flow.py`, `test_bot_dispatcher_wiring.py`
- `tests/integration/test_pipeline.py`
- `docs/BOT.md`, `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/DEVELOPMENT.md`, `PROGRESS.md`

### Проверки (реально выполнено)
- `python -m pytest -q` -> **29 passed** (12 тестов Phase 1–2 + 17 новых тестов бота, пайплайна, хранилища, менеджера задач, UI, конфига и маршрутизации aiogram).
- `python -m compileall -q fragflow cli.py` -> код выхода 0.
- `python cli.py bot --dry-run` без токена -> код выхода 1, JSON-диагностика (`ok=false`, `token_configured=false`), сообщение про `TELEGRAM_BOT_TOKEN`.
- `python cli.py bot` без токена -> код выхода 2, понятное сообщение об ошибке конфигурации.
- `python -m fragflow.bot` без токена -> код выхода 2, то же сообщение в stderr.
- `TELEGRAM_BOT_TOKEN=<тестовый> TELEGRAM_API_SERVER=http://localhost:8081 python cli.py bot --dry-run` -> код выхода 0, токен в выводе отсутствует.
- `python cli.py render --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --game cs2 --style clean --duration 12 --format 16:9 --resolution 1280x720 --fps 30 --seed 42 --use-nvenc off --output ./output/auto_demo.mp4` (CLI `render --engine auto` переведён на общий `run_auto_montage`) -> код выхода 0, MP4 12.0 c, 1280x720, H.264+AAC, 320 781 байт; в `output/auto_demo_artifacts/` — `video_analysis.json`, `music_analysis.json`, `events.json`, `timeline.json`, `project.json`, `render_report.json`; временных каталогов не осталось.
- `python cli.py debug-plot --artifacts-dir ./output/auto_demo_artifacts --output ./output/debug_timeline.svg` -> код выхода 0, SVG пересобран из новых артефактов.
- Реальный пайплайн `run_auto_montage` (libx264, без NVENC) на синтетических клипах и музыке в `tests/integration/test_pipeline.py`: валидный MP4 1280x720 30 fps H.264+AAC, длительность ~6 c, все 6 артефактов + `result.report.json`, неубывающий прогресс до 1.0, отмена до старта -> `RenderCancelled` без `result.mp4`, монтаж без музыки -> предупреждение и `music_analysis.json = null`.
- Маршрутизация aiogram: `dp.feed_update` с фейковой сессией для `/start`, callback `menu:create` (edit_text + FSM), `/status` — инъекция зависимостей работает.
- Сценарий мастера целиком: выбор параметров → загрузка реального синтетического клипа и музыки через фейковый `download` → подтверждение → `submit` → задача выполнена → `send_video` с подписью.

### Результаты тестирования
- `pytest -q`: 29 passed.
- Новые тесты: `test_bot_storage.py` (3), `test_bot_ui.py` (3), `test_bot_manager.py` (3), `test_bot_runtime.py` (3), `test_bot_handlers_flow.py` (1), `test_bot_dispatcher_wiring.py` (1), `test_pipeline.py` (3).

### Ограничения / что не проверено
- **Реальное подключение к Telegram с настоящим токеном не проверялось** (токена в окружении нет): long polling, `getFile`/скачивание, `sendVideo`, лимиты стандартного Bot API. Проверено только фейковой сессией aiogram и фейковым `download`.
- Стили `clean`/`aggressive`/`smooth` в боте только сохраняются в запросе и не влияют на визуальный монтаж (пресеты — Phase 5).
- Webhook не реализован (только polling); FSM-хранилище в памяти — незавершённые мастера теряются при рестарте; TTL-очистка `storage_data` не реализована.
- Лимиты по умолчанию: скачивание 20 МБ, отправка 50 МБ; для файлов больше нужен локальный Bot API Server (`TELEGRAM_API_SERVER`).
- Специализированные детекторы игр отсутствуют — используется универсальная эвристика (`action_peak`/`movement_peak`).
- Длительность ролика может быть меньше выбранной, если не хватает клипов/событий — бот показывает предупреждение в подписи.

### Следующий этап
1. Проверка бота с реальным токеном от @BotFather (long polling, загрузка клипа/музыки, отправка готового видео, поведение при лимитах).
2. Phase 3 (Speed Ramp) по плану выше.

### Как запустить текущую версию
Windows (PowerShell):
```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m pip install pytest
python cli.py check-system
python cli.py make-test-media
python cli.py render --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --duration 12 --resolution 1280x720 --fps 30 --seed 42 --output ./output/auto_demo.mp4
python -m pytest -q
```

Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m pip install pytest
python cli.py check-system
python cli.py make-test-media
python cli.py render --input ./assets/test_media/clips --music ./assets/test_media/music/test_track.wav --duration 12 --resolution 1280x720 --fps 30 --seed 42 --output ./output/auto_demo.mp4
python -m pytest -q
```

---

## Итерация 4 — реальный токен Telegram и исправление гонки загрузок

### Что реализовано
1. **Бот создан через @BotFather** (в Telegram Web): `@fragflow_ai_bot`, имя «FRAGFLOW AI». Токен записан только в `.env` (файл в `.gitignore`), в чат, документацию и логи не выводился.
2. **Профиль бота настроен** через Bot API: описание, краткое описание, команды `/new`, `/status`, `/cancel`, `/help`.
3. **Исправлена гонка при параллельной загрузке клипов** (`fragflow/bot/handlers.py`):
   - Telegram присылает несколько видео подряд (альбом/пачка файлов) отдельными update-ами, aiogram обрабатывает их параллельными задачами; без синхронизации обработчики читали один и тот же старый список клипов из FSM и перезаписывали друг друга (в живом тесте три клипа дали три сообщения «Клипов: 1/30»);
   - добавлен per-user `asyncio.Lock` (`_user_lock`, хранилище `WeakKeyDictionary` по event loop), который сериализует изменения FSM-состояния одного пользователя: загрузка клипов и музыки, кнопки мастера, очистка/отмена, старт задачи; разные пользователи друг друга не блокируют;
   - добавлен регрессионный тест `test_parallel_clip_uploads_are_serialized_per_user` (`SlowDownloadBot` + `asyncio.gather` из трёх загрузок → в FSM 3 клипа, `clip_001..003`, статус «Клипов: 3/30»).
4. **Живая проверка end-to-end** через Telegram Web (реальный аккаунт, реальный бот, реальный FFmpeg).

### Созданные/изменённые файлы (итерация 4)
- `fragflow/bot/handlers.py` — `_user_lock` и синхронизация обработчиков, изменяющих FSM.
- `tests/unit/test_bot_handlers_flow.py` — регрессионный тест параллельной загрузки клипов.
- `PROGRESS.md`, `docs/BOT.md`, `README.md`, `docs/ROADMAP.md`, `docs/DEVELOPMENT.md`.
- `.env` (локально, не коммитится): реальный `TELEGRAM_BOT_TOKEN`, `TELEGRAM_MODE=polling`, `TELEGRAM_MAX_UPLOAD_MB=20`, `TELEGRAM_MAX_SEND_MB=50`.

### Проверки (реально выполнено)
- `python cli.py bot --dry-run` с реальным `.env` -> код выхода 0, токен в выводе отсутствует.
- `getMe` -> `@fragflow_ai_bot` (id 9212291236, `is_bot=true`, имя «FRAGFLOW AI»).
- `python cli.py bot` -> `Start polling` / `Run polling for bot @fragflow_ai_bot`; лог: 15 updates обработано, ошибок и предупреждений нет, токена в логе нет.
- Живой сценарий в Telegram Web: `/start` → меню, `/new` → шаг 1/6, выбор «Counter-Strike 2» → «Clean» → «15 сек» → «16:9 горизонтальный» → альбом из 3 клипов (`clip_01.mp4`, `clip_02.mp4`, `clip_03.mp4`) → сообщения «Клипов: 1/30», «2/30», «3/30» → «Готово» → загрузка `test_track.wav` → подтверждение (3 клипа, 18.0 c; музыка 20.0 c; 1280×720, 30 fps) → «Запустить монтаж».
- Задача `j26122112510641fc`: рендер ~3 c; результат `storage_data/jobs/j26122112510641fc/result.mp4` — 12.0 c, 1280×720, 30 fps, H.264 + AAC, 329 215 байт; 6 артефактов (`video_analysis.json`, `music_analysis.json`, `events.json`, `timeline.json`, `project.json`, `render_report.json`); бот отправил видео через `send_video` с подписью и предупреждением «Длительность сокращена до 12.00 c из-за лимита длины сегмента»; видео воспроизводится в Telegram Web.
- `python -m pytest -q` -> **30 passed** (12 тестов Phase 1–2 + 18 тестов бота/пайплайна, включая новый регрессионный тест).
- `python -m compileall -q fragflow cli.py` -> код выхода 0.

### Ограничения / что не проверено
- **Отмена реального рендера вживую не проверялась** (покрыта автотестами менеджера задач); в живом тесте рендер занял ~3 c.
- **Лимиты стандартного Bot API на больших файлах не проверялись**: живьём загружены клипы по ~160 КБ и музыка 1.8 МБ, отправлено видео 0.3 МБ. Скачивание >20 МБ и отправка >50 МБ (и локальный Bot API Server через `TELEGRAM_API_SERVER`) не проверялись.
- FSM-хранилище в памяти: после рестарта бота незавершённый черновик остаётся на диске «сиротой» (в тесте такой черновик удалён вручную); TTL-очистка `storage_data` не реализована.
- Webhook не реализован (только polling).
- Стили `clean`/`aggressive`/`smooth` по-прежнему только сохраняются в запросе и не влияют на визуальный монтаж (пресеты — Phase 5).
- Специализированные детекторы игр отсутствуют — универсальная эвристика (`action_peak`/`movement_peak`).
- Длительность ролика может быть меньше выбранной при нехватке клипов/событий — бот показывает предупреждение (подтверждено в живом тесте: 12.0 c вместо 15 c).

### Следующий этап
1. Phase 3 (Speed Ramp) по плану выше.
2. Опционально: персистентное FSM-хранилище и TTL-очистка `storage_data`, webhook-режим.

---

## Итерация 5 — Telegram Mini App, лендинг и подготовка GitHub Pages

### Что реализовано
1. **Backend Mini App** (`fragflow/miniapp/`):
   - `auth.py` — проверка подписи Telegram WebApp `initData`: `HMAC-SHA256(secret, data_check_string)`, `secret = HMAC_SHA256(b"WebAppData", bot_token)`; проверка `auth_date` (не старше `MINIAPP_INIT_DATA_MAX_AGE_SECONDS`, не из будущего >300 c), пользователя с положительным `id`, лимит длины строки; источники — заголовок `X-Telegram-Init-Data`, `Authorization: tma <initData>`, query `init_data` (для `<video>`/скачивания). Dev-режим (`--dev`/`MINIAPP_DEV_MODE=true`) принимает `X-Dev-User-Id`/`?dev_user=` только с loopback.
   - `server.py` — aiohttp-приложение: `errors_middleware` → `auth_middleware`, `/api/health` без авторизации, JSON-ошибки `{"ok": false, "error": "…"}` (включая `404` для неизвестных `/api/*`, `413`, `400`), REST API `/api/config`, `/api/me`, `/api/jobs…`, `/api/drafts…`, отдача MP4 через `web.FileResponse` (Range), статика с `Cache-Control: no-cache`, favicon, фоновая TTL-очистка черновиков каждые 10 минут.
   - `drafts.py` — `DraftManager`: один активный черновик на пользователя в `storage_data/drafts/`, потоковая загрузка клипов/музыки с проверкой размера и `ffprobe`, удаление, TTL; `start()` переносит файлы в `storage_data/jobs/<job_id>/source/` и вызывает общий `BotRenderManager.submit(...)`.
   - `runner.py`, `__main__.py` — `check_miniapp_config`, `run_miniapp`: aiohttp-сервер и long polling бота в одном процессе; понятные ошибки конфигурации; `python -m fragflow.miniapp`.
   - `errors.py` — `MiniAppError(message, status)`.
2. **Frontend Mini App** (`fragflow/miniapp/static/`, vanilla JS без сборщика):
   - `index.html`, `styles.css` (тёмная тема, цвета из `--tg-theme-*`, адаптив), `app.js` (~53 КБ), `favicon.svg`.
   - Мастер: параметры (9 игр, 3 стиля, 5 длительностей, 4 формата) → мультивыбор клипов и drag & drop с прогрессом загрузки через `XMLHttpRequest` и удалением лишнего → необязательная музыка с заменой/удалением → подтверждение с переключателем «Отправить ролик в чат» → прогресс по этапам (опрос раз в секунду) и отмена → результат со встроенным `<video>`, статистикой, предупреждениями, «Скачать MP4», «Отправить в чат», «Создать ещё». Если у пользователя уже идёт монтаж — сразу показывается его прогресс. DOM строится безопасно (`textContent`).
3. **Интеграция с ботом**:
   - `fragflow/bot/jobs.py`: `list_jobs`, `active_job`, `send_result_to_chat`, флаг `send_in_progress`/`send_pending`, `status_message_id=None` и `chat_id=user_id` для задач Mini App; `_finalize_done` выставляет `send_in_progress` до `status="done"` и сбрасывает в `finally`.
   - `fragflow/bot/handlers.py`, `keyboards.py`, `texts.py`: команда `/app`, кнопка «Открыть мини-приложение», подсказка без `MINIAPP_PUBLIC_URL`, меню с учётом настроек.
   - `fragflow/bot/runtime.py`: `BOT_COMMANDS` включает `app`; `configure_bot_ui` ставит команды и кнопку меню: `MenuButtonWebApp` при `MINIAPP_PUBLIC_URL` с `https://`, иначе `MenuButtonCommands` (обычная кнопка со списком команд; в ходе живой проверки выяснилось, что Telegram применяет смену кнопки меню с задержкой от секунд до минут, а `MenuButtonDefault` ведёт себя менее предсказуемо — заменено на явный `MenuButtonCommands`).
   - `cli.py miniapp [--dry-run] [--host] [--port] [--public-url] [--dev] [--dev-user]`; `pyproject.toml`: extra `miniapp`, package-data `"fragflow.miniapp" = ["static/*"]`; `.env.example`/`.env`: `MINIAPP_HOST`, `MINIAPP_PORT`, `MINIAPP_PUBLIC_URL`, `MINIAPP_DEV_MODE`, `MINIAPP_INIT_DATA_MAX_AGE_SECONDS`, `MINIAPP_DRAFT_TTL_HOURS`.
4. **Лендинг для GitHub Pages**:
   - `site/` — статичная русскоязычная страница (`index.html`, `styles.css`, `app.js`, `favicon.svg`, `.nojekyll`): hero с иллюстрацией телефона (подписана как иллюстрация, не скриншот), цифры, пайплайн из 4 этапов, блок Mini App, шаги «как это работает», честный блок «Уже работает / Чего пока нет», FAQ, CTA со ссылкой на `https://t.me/fragflow_ai_bot`. Без сборщика, CDN, внешних шрифтов и аналитики; адаптив, `prefers-reduced-motion`, доступные меню и FAQ.
   - `.github/workflows/pages.yml` — деплой `site/` на GitHub Pages (`checkout@v4`, `configure-pages@v5`, `upload-pages-artifact@v3` с `path: site`, `deploy-pages@v4`; права `contents: read`, `pages: write`, `id-token: write`).
   - `tests/unit/test_landing.py` — 3 теста: наличие файлов, отсутствие внешних ресурсов/битых якорей/локальных ссылок, ссылка на бота, отсутствие заявлений про распознавание kill/headshot, корректность workflow.
   - `docs/LANDING.md` — структура, локальный просмотр, проверка, пошаговая публикация на GitHub Pages и статус публикации.

### Созданные/изменённые файлы (итерация 5)
- Новые: `fragflow/miniapp/__init__.py`, `__main__.py`, `auth.py`, `drafts.py`, `errors.py`, `runner.py`, `server.py`, `static/index.html`, `static/styles.css`, `static/app.js`, `static/favicon.svg`; `tests/unit/test_miniapp_auth.py`, `tests/unit/test_miniapp_server.py`, `tests/unit/test_landing.py`; `docs/MINIAPP.md`, `docs/LANDING.md`; `site/index.html`, `site/styles.css`, `site/app.js`, `site/favicon.svg`, `site/.nojekyll`; `.github/workflows/pages.yml`.
- Изменённые: `cli.py`, `pyproject.toml`, `.env.example`, `.env` (локально, не коммитится), `fragflow/bot/jobs.py`, `handlers.py`, `keyboards.py`, `texts.py`, `runtime.py`, `tests/unit/test_bot_ui.py`, `tests/unit/test_bot_runtime.py`, `README.md`, `docs/BOT.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/DEVELOPMENT.md`, `PROGRESS.md`.

### Проверки (реально выполнено)
- `python -m compileall -q fragflow cli.py` → код выхода 0.
- `python -m pytest -q` → **43 passed in 23.07s** (unit + integration; включая 3 теста лендинга, тесты `initData`, HTTP API Mini App, UI/рантайма бота).
- `python cli.py miniapp --dry-run` с реальным `.env` → код выхода 0, токен не выводится.
- **Локальный HTTP E2E** (`python cli.py miniapp` на 127.0.0.1:8088, реальный токен из `.env`, `initData` с настоящей HMAC-подписью, пользователь 555001, `send_to_chat=false`): черновик → PATCH параметров → 3 клипа + WAV → `start` → опрос этапов → задача `j2612221728058136` (~3 c рендера). Результат `storage_data/jobs/j2612221728058136/result.mp4`: 12.0 c, 720×1280, 30 fps, H.264 + AAC, 328 018 байт, предупреждение о сокращении длительности (3 клипа по 6 c); `GET /api/jobs/{id}/video?init_data=…` → `200`, Range `bytes=0-1023` → `206` (1024 байта); `ffprobe` подтвердил потоки; в логах сервера токена нет.
- **UI smoke в headless Chrome** (CDP, dev-режим, отдельное хранилище `tmp/ui_smoke`, фейковый бот): полный проход параметры → 3 клипа через настоящий `<input type=file>` → музыка → подтверждение → выключить автоотправку → запуск → прогресс → результат; `<video>`: `readyState=4`, 720×1280, длительность 12 c, ссылка `?dev_user=…`; статистика и предупреждение на месте; ручная «Отправить в чат» успешна; «Создать ещё» → экран параметров; ошибок JS нет. По ходу найдены и исправлены: неверная проверка экрана `clips` в `app.js`, перекрытие `hidden` правилом `.alert`, кэширование статики браузером (добавлен `Cache-Control: no-cache`), 404 favicon.
- **Bot API, реальный бот `@fragflow_ai_bot`**: `python cli.py miniapp --public-url https://<туннель>` → `getChatMenuButton` = `{"type": "web_app", "text": "FRAGFLOW AI", "web_app": {"url": "https://<туннель>/"}}`; `getMyCommands` = `new, app, status, cancel, help`. После запусков без `MINIAPP_PUBLIC_URL` кнопка меню возвращена в обычное состояние: `getChatMenuButton` = `{"type": "commands"}` (проверено трёхкратно с паузами); нерабочий URL в меню не остался. Наблюдение: Telegram применяет смену кнопки меню с задержкой от секунд до минут.
- **Лендинг**: headless Chrome (CDP), desktop 1440×900 и mobile 390×844 (DPR 2): скриншоты первых экранов и полной страницы, ошибок JS/лога нет, горизонтального переполнения нет (`scrollWidth == innerWidth`), мобильное меню открывается/закрывается по клику и якорю (`aria-expanded` меняется), FAQ раскрывается; 6 ссылок на бота; CSS и JS загружаются. `tests/unit/test_landing.py` → 3 passed.
- **Публичный HTTPS-туннель (попытка)**: `cloudflared 2026.12.2` скачан с GitHub Releases; quick tunnel создавался и регистрировал соединение, но его hostname не резолвился публично (DNS `NXDOMAIN`, через edge — Cloudflare error 1016 «Origin DNS error»); `localhost.run` (с ключом и без) не выдал URL / соединение закрывалось по таймауту, `serveo.net` выдал URL, но соединение сбрасывалось (локально и через внешний fetch), `pinggy.io` не выдал URL. Публично доступный адрес получить не удалось.
- **GitHub Pages**: в окружении нет `git`, `gh`, `GITHUB_TOKEN`/`GH_TOKEN`, учётных данных GitHub и подключённого браузера, проект не является git-репозиторием — публикация не выполнялась; готовы `site/`, workflow и инструкция `docs/LANDING.md`.

### Ограничения / что не проверено
- Открытие Mini App в **реальном клиенте Telegram** и прохождение сценария через Telegram WebView не проверены: нужен вход в аккаунт Telegram и публично доступный HTTPS-адрес; в этой сети туннели не дали рабочего публичного адреса.
- Большие файлы (>20 МБ загрузка / >50 МБ отправка), локальный Bot API Server через Mini App и отмена реального FFmpeg-рендера через кнопку Mini App вживую не проверялись (отмена покрыта автотестами и HTTP-тестом с блокирующим пайплайном).
- Реестры черновиков и задач Mini App — в памяти процесса; после перезапуска история задач через API недоступна, папки завершённых задач автоматически не чистятся. Webhook не реализован.
- Стили `clean`/`aggressive`/`smooth` не влияют на визуальный монтаж (пресеты — Phase 5); детектор универсальный (`action_peak`/`movement_peak`), без `kill`/`headshot`.
- Лендинг **не опубликован** на GitHub Pages (см. выше); после публикации нужно добавить ссылку в описание бота и README.

### Следующий этап
1. Опубликовать лендинг на GitHub Pages по `docs/LANDING.md` (создать публичный репозиторий, запушить `main`, включить Source: GitHub Actions) и добавить полученный URL в описание бота.
2. Поднять рабочий публичный HTTPS (постоянный reverse proxy с сертификатом или туннель), указать в `MINIAPP_PUBLIC_URL`, проверить Mini App в реальном Telegram-клиенте; в перспективе — постоянный хостинг, персистентные черновики/задачи (Redis/SQLite) и TTL-очистка `storage_data/jobs`.
3. Phase 3 (Speed Ramp) по плану выше.

### Как запустить текущую версию (Mini App и лендинг)
```powershell
python cli.py miniapp --dry-run
python cli.py miniapp                              # бот + HTTP на 127.0.0.1:8088
python cli.py miniapp --dev                        # локальная отладка: http://127.0.0.1:8088/?dev_user=1001
python cli.py miniapp --public-url https://<ваш-https-туннель>
# с туннелем: кнопка меню WebApp и /app; без него — обычная кнопка команд

python -m http.server 8090 --bind 127.0.0.1 --directory site   # лендинг локально: http://127.0.0.1:8090/
python -m pytest -q
```
