from __future__ import annotations

from html import escape
from typing import Any

from .constants import FORMAT_OPTIONS, GAME_LABELS, STYLE_LABELS

MAIN_MENU_TEXT = (
    "👋 <b>FRAGFLOW AI</b>\n\n"
    "Автоматически соберу динамичный ролик из ваших игровых клипов под музыку.\n"
    "Локальный монтаж: без платных API и облачных нейросетей.\n\n"
    "Нажмите «Создать ролик», чтобы выбрать игру, стиль, длительность и формат, "
    "загрузить клипы и музыку. Или откройте мини-приложение кнопкой ниже / командой /app — "
    "там удобнее загружать файлы и смотреть результат."
)

HELP_TEXT = (
    "❓ <b>Как пользоваться ботом</b>\n\n"
    "1. /new или «Создать ролик» — запустить мастер.\n"
    "2. Выберите игру, стиль, длительность (до 90 c) и формат кадра.\n"
    "3. Пришлите один или несколько видеоклипов (можно файлом или как видео).\n"
    "4. При желании пришлите музыку (MP3, WAV, OGG, M4A, FLAC).\n"
    "5. Проверьте параметры и нажмите «Запустить монтаж».\n\n"
    "<b>Команды</b>\n"
    "/new — новый ролик\n"
    "/app — открыть мини-приложение\n"
    "/status — статус активного монтажа\n"
    "/cancel — отменить мастер и активный монтаж\n"
    "/help — эта справка\n\n"
    "<b>Ограничения</b>\n"
    "• До 30 клипов; длительность ролика — до 90 секунд.\n"
    "• Размер одного загружаемого файла ограничен настройкой бота "
    "(по умолчанию 20 МБ; для локального Bot API Server лимит можно поднять).\n"
    "• Готовое видео отправляется, если его размер не превышает лимит отправки "
    "(по умолчанию 50 МБ).\n"
    "• Пока используется универсальный анализ движения, вспышек и звука: "
    "бот честно помечает пики как action_peak/movement_peak и не выдаёт их за kill/headshot.\n"
    "• Стили сохраняются в проекте, но визуальные пресеты и speed ramp появятся позже.\n\n"
    "Если клипов или событий мало для выбранной длительности, ролик может получиться короче — "
    "бот покажет предупреждение."
)

GAME_PROMPT = (
    "🎮 <b>Шаг 1/6. Выберите игру</b>\n\n"
    "Пока для всех игр используется универсальный анализ движения и звука; "
    "специализированные детекторы появятся позже."
)

STYLE_PROMPT = (
    "✨ <b>Шаг 2/6. Выберите стиль</b>\n\n"
    "Сейчас стиль сохраняется в проекте и таймлайне; визуальные пресеты, "
    "speed ramp и эффекты подключаются в следующих версиях."
)

DURATION_PROMPT = (
    "⏱ <b>Шаг 3/6. Выберите длительность ролика</b>\n\n"
    "Максимум — 90 секунд. Если клипов или найденных событий недостаточно, "
    "итоговый ролик может быть короче — бот предупредит об этом."
)

FORMAT_PROMPT = (
    "🖼 <b>Шаг 4/6. Выберите формат кадра</b>\n\n"
    "Частота кадров результата — 30 fps."
)


def clips_prompt(max_clips: int, max_clip_seconds: int, max_upload_mb: int) -> str:
    return (
        "📹 <b>Шаг 5/6. Загрузите клипы</b>\n\n"
        f"Присылайте видео по одному или несколько подряд.\n"
        f"• До {max_clips} клипов, каждый длительностью до {max_clip_seconds} c.\n"
        f"• Один файл — до {max_upload_mb} МБ.\n\n"
        "Когда все клипы загружены, нажмите «✅ Готово».\n"
        "Кнопка «🗑 Очистить» удаляет загруженные клипы."
    )


def music_prompt() -> str:
    return (
        "🎵 <b>Шаг 6/6. Добавьте музыку</b>\n\n"
        "Пришлите аудиофайл (MP3, WAV, OGG, M4A, FLAC) — бот определит BPM, биты и секции, "
        "а затем синхронизирует склейки с ритмом.\n\n"
        "Можно нажать «⏭ Без музыки»: тогда ролик будет собран по фиксированной сетке склеек."
    )


def clips_status_text(clips: list[dict[str, Any]], max_clips: int) -> str:
    total = sum(float(c.get("duration") or 0.0) for c in clips)
    lines = [
        "📹 <b>Загруженные клипы</b>",
        f"Клипов: {len(clips)}/{max_clips} • суммарно {total:.1f} c",
        "",
    ]
    for i, clip in enumerate(clips, start=1):
        name = escape(str(clip.get("name") or clip.get("file") or f"clip_{i}"))
        dur = float(clip.get("duration") or 0.0)
        lines.append(f"{i}. {name} — {dur:.1f} c")
    lines.append("")
    lines.append("Пришлите ещё клип или нажмите «✅ Готово».")
    return "\n".join(lines)


def confirm_text(data: dict[str, Any]) -> str:
    game = str(data.get("game") or "generic")
    style = str(data.get("style") or "clean")
    duration = int(float(data.get("duration") or 30))
    fmt = str(data.get("format") or "16:9")
    label, width, height = FORMAT_OPTIONS.get(fmt, FORMAT_OPTIONS["16:9"])
    clips: list[dict[str, Any]] = list(data.get("clips") or [])
    music = data.get("music") or None
    total = sum(float(c.get("duration") or 0.0) for c in clips)

    lines = [
        "🎬 <b>Проверьте параметры монтажа</b>",
        "",
        f"🎮 Игра: {escape(GAME_LABELS.get(game, game))}",
        f"✨ Стиль: {escape(STYLE_LABELS.get(style, style))}",
        f"⏱ Длительность: до {duration} c",
        f"🖼 Формат: {escape(label)} ({width}×{height}), 30 fps",
        f"📹 Клипов: {len(clips)} (суммарно {total:.1f} c)",
    ]
    if music:
        lines.append(
            f"🎵 Музыка: {escape(str(music.get('name') or 'audio'))} "
            f"({float(music.get('duration') or 0.0):.1f} c)"
        )
    else:
        lines.append("🎵 Музыка: без музыки (без beat-sync)")
    lines.extend(
        [
            "",
            "Если клипов или событий недостаточно для выбранной длительности, "
            "ролик может получиться короче — бот покажет предупреждение.",
            "Нажмите «🚀 Запустить монтаж».",
        ]
    )
    return "\n".join(lines)


def progress_bar(progress: float, width: int = 10) -> str:
    p = max(0.0, min(1.0, float(progress)))
    filled = int(round(p * width))
    return "█" * filled + "░" * (width - filled)


def progress_text(progress: float, stage: str, job_id: str) -> str:
    p = max(0.0, min(1.0, float(progress)))
    return (
        "🎬 <b>Монтаж выполняется</b>\n\n"
        f"Этап: {escape(stage)}\n"
        f"Прогресс: {progress_bar(p)} {int(round(p * 100))}%\n\n"
        f"Задача: <code>{escape(job_id)}</code>\n"
        "Можно нажать «❌ Отменить монтаж» — текущая задача будет остановлена."
    )


def queued_text(job_id: str) -> str:
    return (
        "⏳ <b>Задача поставлена в очередь</b>\n\n"
        f"Задача: <code>{escape(job_id)}</code>\n"
        "Как только освободится слот рендера, бот начнёт монтаж и будет обновлять прогресс."
    )


def done_status_text(job_id: str, result: dict[str, Any]) -> str:
    duration = float(result.get("duration") or 0.0)
    width = int(result.get("width") or 0)
    height = int(result.get("height") or 0)
    segments = int(result.get("segments") or 0)
    return (
        "✅ <b>Монтаж завершён</b>\n\n"
        f"Длительность: {duration:.1f} c • {width}×{height} • сегментов: {segments}\n"
        f"Задача: <code>{escape(job_id)}</code>\n\n"
        "Отправляю готовое видео…"
    )


def result_caption(job_id: str, result: dict[str, Any]) -> str:
    duration = float(result.get("duration") or 0.0)
    width = int(result.get("width") or 0)
    height = int(result.get("height") or 0)
    fps = int(result.get("fps") or 0)
    game = str(result.get("game") or "generic")
    style = str(result.get("style") or "clean")
    size_mb = float(result.get("size_bytes") or 0) / (1024 * 1024)
    lines = [
        "🎬 <b>FRAGFLOW AI</b>",
        f"{duration:.1f} c • {width}×{height} • {fps} fps • {size_mb:.1f} МБ",
        f"Игра: {escape(GAME_LABELS.get(game, game))} • Стиль: {escape(STYLE_LABELS.get(style, style))}",
        f"Задача: <code>{escape(job_id)}</code>",
    ]
    warnings = [str(w) for w in (result.get("warnings") or []) if str(w).strip()]
    if warnings:
        lines.append("")
        lines.append("⚠️ Предупреждения:")
        for w in warnings[:3]:
            lines.append(f"• {escape(w)}")
        if len(warnings) > 3:
            lines.append(f"• …и ещё {len(warnings) - 3}")
    text = "\n".join(lines)
    if len(text) > 1000:
        text = text[:997] + "…"
    return text


def failed_text(job_id: str, error: str) -> str:
    short = " ".join(str(error).split())
    if len(short) > 400:
        short = short[:397] + "…"
    return (
        "⚠️ <b>Не удалось собрать ролик</b>\n\n"
        f"Задача: <code>{escape(job_id)}</code>\n"
        f"Причина: {escape(short)}\n\n"
        "Проверьте клипы/музыку и попробуйте ещё раз."
    )


def cancelled_text(job_id: str) -> str:
    return (
        "❌ <b>Монтаж отменён</b>\n\n"
        f"Задача: <code>{escape(job_id)}</code>\n"
        "Исходные клипы остались в хранилище бота."
    )


def result_too_large_text(job_id: str, size_mb: float, limit_mb: int) -> str:
    return (
        "✅ <b>Ролик готов</b>, но его не удалось отправить автоматически.\n\n"
        f"Размер файла: {size_mb:.1f} МБ — больше лимита отправки Telegram ({limit_mb} МБ).\n"
        f"Задача: <code>{escape(job_id)}</code>\n\n"
        "Уменьшите длительность/разрешение или поднимите лимит через локальный Bot API Server "
        "(переменные TELEGRAM_MAX_SEND_MB и TELEGRAM_API_SERVER)."
    )


def result_send_failed_text(job_id: str, error: str) -> str:
    short = " ".join(str(error).split())
    if len(short) > 250:
        short = short[:247] + "…"
    return (
        "⚠️ <b>Ролик готов, но отправить его в чат не удалось</b>\n\n"
        f"Задача: <code>{escape(job_id)}</code>\n"
        f"Ошибка Telegram: {escape(short)}\n\n"
        "Файл сохранён в хранилище бота; можно запросить повторную отправку позже."
    )


def active_job_status_text(job_id: str, status: str, progress: float, stage: str) -> str:
    if status == "queued":
        return f"⏳ Задача <code>{escape(job_id)}</code> в очереди."
    if status == "running":
        return (
            f"🎬 Задача <code>{escape(job_id)}</code> выполняется.\n"
            f"Этап: {escape(stage)}\n"
            f"Прогресс: {progress_bar(progress)} {int(round(max(0.0, min(1.0, progress)) * 100))}%"
        )
    return f"Задача <code>{escape(job_id)}</code>: {escape(status)}"
