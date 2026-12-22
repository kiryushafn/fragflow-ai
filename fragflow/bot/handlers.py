from __future__ import annotations

import asyncio
import weakref
from html import escape
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from fragflow.core.config import Settings
from fragflow.core.exceptions import MediaError
from fragflow.core.logging import get_logger
from fragflow.engine.games import normalize_game
from fragflow.engine.media.ingest import load_clips
from fragflow.engine.media.probe import probe_media
from fragflow.engine.pipeline import MontageRequest

from . import keyboards, texts
from .constants import (
    AUDIO_EXTENSIONS,
    DEFAULT_FPS,
    DEFAULT_SEED,
    DURATION_OPTIONS,
    FORMAT_OPTIONS,
    GAME_LABELS,
    MIME_EXTENSIONS,
    STYLE_LABELS,
    VIDEO_EXTENSIONS,
    format_resolution,
)
from .jobs import ActiveJobError, BotRenderManager
from .states import FlowStates
from .storage import JobStorage

logger = get_logger(__name__)


# --------------------------------------------------------------------------- helpers
def _uid(message: Message) -> int:
    return int(message.from_user.id) if message.from_user is not None else int(message.chat.id)


_USER_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[int, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)


def _user_lock(user_id: int) -> asyncio.Lock:
    """Lock на пользователя (в пределах текущего event loop).

    Telegram присылает несколько файлов подряд отдельными update-ами, и aiogram
    обрабатывает их параллельными задачами. Без блокировки обработчики читают
    один и тот же старый список клипов из FSM и перезаписывают друг друга.
    """
    loop = asyncio.get_running_loop()
    locks = _USER_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _USER_LOCKS[loop] = locks
    uid = int(user_id)
    lock = locks.get(uid)
    if lock is None:
        lock = asyncio.Lock()
        locks[uid] = lock
    return lock


async def _show_callback(
    callback: CallbackQuery,
    text: str,
    markup: InlineKeyboardMarkup | None = None,
) -> None:
    message = callback.message
    if isinstance(message, Message):
        try:
            await message.edit_text(text, reply_markup=markup)
            return
        except TelegramAPIError as exc:
            if "message is not modified" in str(exc).lower():
                return
            logger.debug("Не удалось изменить сообщение callback: %s", exc)
    if callback.bot is not None:
        await callback.bot.send_message(callback.from_user.id, text, reply_markup=markup)


async def _cleanup_state_draft(state: FSMContext, storage: JobStorage, user_id: int) -> None:
    data = await state.get_data()
    draft_id = data.get("draft_id")
    if draft_id:
        storage.cleanup_draft(user_id, str(draft_id))


async def _begin_flow(
    state: FSMContext,
    storage: JobStorage,
    user_id: int,
) -> str:
    async with _user_lock(user_id):
        await _cleanup_state_draft(state, storage, user_id)
        await state.clear()
        draft_id = storage.new_draft_id()
        await state.set_state(FlowStates.game)
        await state.set_data({"draft_id": draft_id, "clips": [], "music": None})
    return draft_id


def _extension_from_name(
    name: str | None,
    mime: str | None,
    allowed: set[str],
    fallback: str,
) -> str:
    if name:
        ext = Path(name).suffix.lower()
        if ext in allowed:
            return ext
    if mime:
        ext = MIME_EXTENSIONS.get(mime.lower().split(";")[0].strip())
        if ext and ext in allowed:
            return ext
    return fallback


def _video_upload(message: Message) -> dict[str, Any] | None:
    if message.video is not None:
        v = message.video
        name = v.file_name or "video.mp4"
        return {
            "file_id": v.file_id,
            "file_name": name,
            "file_size": v.file_size,
            "ext": _extension_from_name(name, v.mime_type, VIDEO_EXTENSIONS, ".mp4"),
        }
    if message.animation is not None:
        a = message.animation
        name = a.file_name or "animation.mp4"
        return {
            "file_id": a.file_id,
            "file_name": name,
            "file_size": a.file_size,
            "ext": _extension_from_name(name, a.mime_type, VIDEO_EXTENSIONS, ".mp4"),
        }
    if message.document is not None:
        d = message.document
        name = d.file_name or "video.mp4"
        ext = Path(name).suffix.lower()
        mime = (d.mime_type or "").lower()
        if mime.startswith("video/") or ext in VIDEO_EXTENSIONS:
            return {
                "file_id": d.file_id,
                "file_name": name,
                "file_size": d.file_size,
                "ext": _extension_from_name(name, mime, VIDEO_EXTENSIONS, ".mp4"),
            }
    return None


def _audio_upload(message: Message) -> dict[str, Any] | None:
    if message.audio is not None:
        a = message.audio
        name = a.file_name or "music.mp3"
        return {
            "file_id": a.file_id,
            "file_name": name,
            "file_size": a.file_size,
            "ext": _extension_from_name(name, a.mime_type, AUDIO_EXTENSIONS, ".mp3"),
        }
    if message.document is not None:
        d = message.document
        name = d.file_name or "music.mp3"
        ext = Path(name).suffix.lower()
        mime = (d.mime_type or "").lower()
        if mime.startswith("audio/") or ext in AUDIO_EXTENSIONS:
            return {
                "file_id": d.file_id,
                "file_name": name,
                "file_size": d.file_size,
                "ext": _extension_from_name(name, mime, AUDIO_EXTENSIONS, ".mp3"),
            }
    return None


async def _download_to(
    bot: Bot,
    file_id: str,
    dest: Path,
    declared_size: int | None,
    limit_mb: int,
) -> tuple[bool, str | None]:
    limit_bytes = limit_mb * 1024 * 1024
    if declared_size is not None and declared_size > limit_bytes:
        return (
            False,
            f"Файл слишком большой: {declared_size / (1024 * 1024):.1f} МБ (лимит {limit_mb} МБ).",
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        await bot.download(file_id, destination=dest)
    except Exception as exc:
        logger.exception("Ошибка скачивания файла из Telegram")
        dest.unlink(missing_ok=True)
        return False, f"Не удалось скачать файл из Telegram: {exc}"
    if not dest.is_file() or dest.stat().st_size == 0:
        dest.unlink(missing_ok=True)
        return False, "Telegram вернул пустой файл."
    if dest.stat().st_size > limit_bytes:
        size_mb = dest.stat().st_size / (1024 * 1024)
        dest.unlink(missing_ok=True)
        return False, f"Файл слишком большой: {size_mb:.1f} МБ (лимит {limit_mb} МБ)."
    return True, None


async def _send_chat_action(bot: Bot, chat_id: int, action: ChatAction) -> None:
    try:
        await bot.send_chat_action(chat_id=chat_id, action=action)
    except Exception:  # индикатор набора не критичен для загрузки
        pass


# --------------------------------------------------------------------------- commands
async def cmd_start(
    message: Message,
    state: FSMContext,
    job_storage: JobStorage,
    settings: Settings,
) -> None:
    uid = _uid(message)
    async with _user_lock(uid):
        await _cleanup_state_draft(state, job_storage, uid)
        await state.clear()
    await message.answer(
        texts.MAIN_MENU_TEXT,
        reply_markup=keyboards.main_menu_keyboard(settings.miniapp_public_url),
    )


async def cmd_new(message: Message, state: FSMContext, job_storage: JobStorage) -> None:
    await _begin_flow(state, job_storage, _uid(message))
    await message.answer(texts.GAME_PROMPT, reply_markup=keyboards.game_keyboard())


async def cmd_help(message: Message, settings: Settings) -> None:
    await message.answer(
        texts.HELP_TEXT,
        reply_markup=keyboards.back_to_menu_keyboard(settings.miniapp_public_url),
    )


async def cmd_app(message: Message, settings: Settings) -> None:
    url = (settings.miniapp_public_url or "").strip()
    if not url.startswith("https://"):
        await message.answer(
            "🎛 Мини-приложение пока не настроено.\n\n"
            "Укажите в .env публичный HTTPS-адрес в MINIAPP_PUBLIC_URL "
            "(например, из туннеля cloudflared) и запустите: python cli.py miniapp"
        )
        return
    await message.answer(
        "🎛 <b>FRAGFLOW AI — мини-приложение</b>\n\n"
        "Выберите параметры, загрузите клипы и музыку, запустите монтаж и смотрите "
        "результат прямо в Telegram — без переписки с ботом.",
        reply_markup=keyboards.miniapp_keyboard(url),
    )


async def cmd_status(message: Message, render_manager: BotRenderManager) -> None:
    job = render_manager.active_job(_uid(message))
    if job is None:
        await message.answer("Активных задач монтажа нет.")
        return
    await message.answer(
        texts.active_job_status_text(job.job_id, job.status, job.progress, job.stage),
        reply_markup=keyboards.cancel_job_keyboard(job.job_id),
    )


async def cmd_cancel(
    message: Message,
    state: FSMContext,
    job_storage: JobStorage,
    render_manager: BotRenderManager,
) -> None:
    uid = _uid(message)
    async with _user_lock(uid):
        had_flow = bool(await state.get_state())
        await _cleanup_state_draft(state, job_storage, uid)
        await state.clear()

    parts: list[str] = []
    if had_flow:
        parts.append("Мастер создания ролика сброшен.")
    cancelled = await render_manager.cancel_user_jobs(uid)
    if cancelled is not None:
        job, status = cancelled
        if status == "cancelling":
            parts.append(
                f"Отмена задачи <code>{escape(job.job_id)}</code> запрошена — "
                "бот остановит рендер и обновит сообщение."
            )
        elif status == "cancelled":
            parts.append(f"Задача <code>{escape(job.job_id)}</code> отменена.")
        elif status == "finished":
            parts.append(f"Задача <code>{escape(job.job_id)}</code> уже завершена.")
    if not parts:
        parts.append("Нечего отменять: активного мастера или монтажа нет.")
    await message.answer("\n".join(parts), reply_markup=keyboards.main_menu_keyboard())


# --------------------------------------------------------------------------- menu callbacks
async def cb_menu_home(callback: CallbackQuery, settings: Settings) -> None:
    await callback.answer()
    await _show_callback(
        callback,
        texts.MAIN_MENU_TEXT,
        keyboards.main_menu_keyboard(settings.miniapp_public_url),
    )


async def cb_menu_help(callback: CallbackQuery, settings: Settings) -> None:
    await callback.answer()
    await _show_callback(
        callback,
        texts.HELP_TEXT,
        keyboards.back_to_menu_keyboard(settings.miniapp_public_url),
    )


async def cb_menu_create(
    callback: CallbackQuery,
    state: FSMContext,
    job_storage: JobStorage,
) -> None:
    await _begin_flow(state, job_storage, int(callback.from_user.id))
    await callback.answer()
    await _show_callback(callback, texts.GAME_PROMPT, keyboards.game_keyboard())


# --------------------------------------------------------------------------- flow callbacks
async def cb_flow_game(callback: CallbackQuery, state: FSMContext) -> None:
    code = (callback.data or "").split(":", 2)[2]
    if code not in GAME_LABELS:
        await callback.answer("Неизвестная игра. Нажмите /new.", show_alert=True)
        return
    async with _user_lock(int(callback.from_user.id)):
        data = await state.get_data()
        if not data.get("draft_id"):
            await callback.answer("Сессия устарела. Нажмите /new, чтобы начать заново.", show_alert=True)
            return
        await state.update_data(game=code)
        await state.set_state(FlowStates.style)
    await callback.answer()
    await _show_callback(callback, texts.STYLE_PROMPT, keyboards.style_keyboard())


async def cb_flow_style(callback: CallbackQuery, state: FSMContext) -> None:
    code = (callback.data or "").split(":", 2)[2]
    if code not in STYLE_LABELS:
        await callback.answer("Неизвестный стиль. Нажмите /new.", show_alert=True)
        return
    async with _user_lock(int(callback.from_user.id)):
        data = await state.get_data()
        if not data.get("draft_id"):
            await callback.answer("Сессия устарела. Нажмите /new, чтобы начать заново.", show_alert=True)
            return
        await state.update_data(style=code)
        await state.set_state(FlowStates.duration)
    await callback.answer()
    await _show_callback(callback, texts.DURATION_PROMPT, keyboards.duration_keyboard())


async def cb_flow_duration(callback: CallbackQuery, state: FSMContext) -> None:
    raw = (callback.data or "").split(":", 2)[2]
    try:
        duration = int(raw)
    except ValueError:
        duration = -1
    if duration not in DURATION_OPTIONS:
        await callback.answer("Недопустимая длительность. Нажмите /new.", show_alert=True)
        return
    async with _user_lock(int(callback.from_user.id)):
        data = await state.get_data()
        if not data.get("draft_id"):
            await callback.answer("Сессия устарела. Нажмите /new, чтобы начать заново.", show_alert=True)
            return
        await state.update_data(duration=duration)
        await state.set_state(FlowStates.format)
    await callback.answer()
    await _show_callback(callback, texts.FORMAT_PROMPT, keyboards.format_keyboard())


async def cb_flow_format(
    callback: CallbackQuery,
    state: FSMContext,
    settings: Settings,
) -> None:
    code = (callback.data or "").split(":", 2)[2]
    if code not in FORMAT_OPTIONS:
        await callback.answer("Неизвестный формат. Нажмите /new.", show_alert=True)
        return
    async with _user_lock(int(callback.from_user.id)):
        data = await state.get_data()
        if not data.get("draft_id"):
            await callback.answer("Сессия устарела. Нажмите /new, чтобы начать заново.", show_alert=True)
            return
        await state.update_data(format=code)
        await state.set_state(FlowStates.clips)
    await callback.answer()
    await _show_callback(
        callback,
        texts.clips_prompt(
            settings.max_clips,
            settings.max_clip_duration_seconds,
            settings.telegram_max_upload_mb,
        ),
        keyboards.clips_keyboard(),
    )


async def cb_clips_clear(
    callback: CallbackQuery,
    state: FSMContext,
    job_storage: JobStorage,
    settings: Settings,
) -> None:
    uid = int(callback.from_user.id)
    async with _user_lock(uid):
        data = await state.get_data()
        draft_id = data.get("draft_id")
        if not draft_id:
            await callback.answer("Сессия устарела. Нажмите /new.", show_alert=True)
            return
        clips: list[dict[str, Any]] = list(data.get("clips") or [])
        if not clips:
            await callback.answer("Клипы ещё не загружены.")
            return
        draft_dir = job_storage.draft_dir(uid, str(draft_id))
        for clip in clips:
            name = Path(str(clip.get("file") or "")).name
            if name:
                (draft_dir / name).unlink(missing_ok=True)
        await state.update_data(clips=[])
    await callback.answer("Клипы очищены")
    await _show_callback(
        callback,
        texts.clips_prompt(
            settings.max_clips,
            settings.max_clip_duration_seconds,
            settings.telegram_max_upload_mb,
        ),
        keyboards.clips_keyboard(),
    )


async def cb_clips_done(callback: CallbackQuery, state: FSMContext) -> None:
    async with _user_lock(int(callback.from_user.id)):
        data = await state.get_data()
        if not data.get("draft_id"):
            await callback.answer("Сессия устарела. Нажмите /new.", show_alert=True)
            return
        if not data.get("clips"):
            await callback.answer("Сначала загрузите хотя бы один клип.", show_alert=True)
            return
        await state.set_state(FlowStates.music)
    await callback.answer()
    await _show_callback(callback, texts.music_prompt(), keyboards.music_keyboard())


async def cb_music_skip(callback: CallbackQuery, state: FSMContext) -> None:
    async with _user_lock(int(callback.from_user.id)):
        data = await state.get_data()
        if not data.get("draft_id"):
            await callback.answer("Сессия устарела. Нажмите /new.", show_alert=True)
            return
        if not data.get("clips"):
            await callback.answer("Сначала загрузите хотя бы один клип.", show_alert=True)
            return
        await state.update_data(music=None)
        await state.set_state(FlowStates.confirm)
    await callback.answer("Музыка не выбрана")
    data = await state.get_data()
    await _show_callback(callback, texts.confirm_text(data), keyboards.confirm_keyboard())


async def cb_flow_cancel(
    callback: CallbackQuery,
    state: FSMContext,
    job_storage: JobStorage,
) -> None:
    uid = int(callback.from_user.id)
    async with _user_lock(uid):
        await _cleanup_state_draft(state, job_storage, uid)
        await state.clear()
    await callback.answer("Отменено")
    await _show_callback(
        callback,
        "❌ Действие отменено. Черновик загрузок удалён.",
        keyboards.main_menu_keyboard(),
    )


# --------------------------------------------------------------------------- job callbacks
async def cb_job_start(
    callback: CallbackQuery,
    state: FSMContext,
    settings: Settings,
    job_storage: JobStorage,
    render_manager: BotRenderManager,
) -> None:
    uid = int(callback.from_user.id)
    async with _user_lock(uid):
        data = await state.get_data()
        draft_id = data.get("draft_id")
        clips: list[dict[str, Any]] = list(data.get("clips") or [])
        if not draft_id or not clips:
            await callback.answer("Сессия устарела. Запустите /new.", show_alert=True)
            return
        message = callback.message
        if message is None:
            await callback.answer("Сообщение недоступно. Нажмите /new.", show_alert=True)
            return

        fmt = str(data.get("format") or "16:9")
        width, height = format_resolution(fmt)
        music = data.get("music") or None
        request = MontageRequest(
            clips=[],
            music=None,
            game=normalize_game(str(data.get("game") or "generic")),
            style=str(data.get("style") or "clean"),
            duration=float(data.get("duration") or 30),
            width=width,
            height=height,
            fps=DEFAULT_FPS,
            seed=DEFAULT_SEED,
            format=fmt,
            order="auto",
            use_nvenc=settings.use_nvenc,
        )
        try:
            job = await render_manager.submit(
                user_id=uid,
                chat_id=int(message.chat.id),
                status_message_id=int(message.message_id),
                draft_id=str(draft_id),
                request=request,
                clip_files=[str(c["file"]) for c in clips],
                music_file=str(music["file"]) if music else None,
            )
        except ActiveJobError as exc:
            await callback.answer(str(exc), show_alert=True)
            return
        except Exception as exc:
            logger.exception("Не удалось поставить задачу монтажа в очередь")
            # Черновик мог быть частично перенесён — сбрасываем мастер, чтобы не запустить битую задачу.
            await _cleanup_state_draft(state, job_storage, uid)
            await state.clear()
            await callback.answer(
                f"Не удалось запустить монтаж: {str(exc)[:200]}. Нажмите /new и попробуйте снова.",
                show_alert=True,
            )
            return
        await state.clear()
    await callback.answer(f"Монтаж запущен: {job.job_id}")


async def cb_job_cancel(callback: CallbackQuery, render_manager: BotRenderManager) -> None:
    job_id = (callback.data or "").split(":", 2)[2]
    status = await render_manager.cancel_job(job_id, int(callback.from_user.id))
    messages = {
        "not_found": "Задача не найдена или уже недоступна.",
        "finished": "Задача уже завершена.",
        "cancelled": "Задача отменена.",
        "cancelling": "Отмена запрошена — останавливаю рендер…",
    }
    text = messages.get(status, "Статус задачи обновлён.")
    await callback.answer(text, show_alert=status in {"not_found", "finished"})


async def cb_unknown(callback: CallbackQuery) -> None:
    await callback.answer("Кнопка устарела. Нажмите /new, чтобы начать заново.", show_alert=True)


# --------------------------------------------------------------------------- clip uploads
async def msg_clip_upload(
    message: Message,
    state: FSMContext,
    settings: Settings,
    job_storage: JobStorage,
    bot: Bot,
) -> None:
    uid = _uid(message)
    async with _user_lock(uid):
        data = await state.get_data()
        draft_id = data.get("draft_id")
        if not draft_id:
            await message.answer("Сессия устарела. Нажмите /new, чтобы начать заново.")
            return
        upload = _video_upload(message)
        if upload is None:
            await message.answer(
                "⚠️ Это не видеофайл. Пришлите видео (MP4, MOV, MKV, WEBM, AVI, M4V) "
                "или нажмите «✅ Готово».",
                reply_markup=keyboards.clips_keyboard(),
            )
            return

        clips: list[dict[str, Any]] = list(data.get("clips") or [])
        if len(clips) >= settings.max_clips:
            await message.answer(
                f"⚠️ Достигнут лимит: {settings.max_clips} клипов. "
                "Нажмите «✅ Готово» или очистите список.",
                reply_markup=keyboards.clips_keyboard(),
            )
            return

        await _send_chat_action(bot, message.chat.id, ChatAction.UPLOAD_VIDEO)
        filename = f"clip_{len(clips) + 1:03d}{upload['ext']}"
        draft_dir = job_storage.draft_dir(uid, str(draft_id))
        dest = draft_dir / filename
        ok, error = await _download_to(
            bot,
            str(upload["file_id"]),
            dest,
            upload.get("file_size"),
            settings.telegram_max_upload_mb,
        )
        if not ok:
            await message.answer(
                f"⚠️ {escape(error or 'Не удалось загрузить файл')}",
                reply_markup=keyboards.clips_keyboard(),
            )
            return

        try:
            sources = await asyncio.to_thread(load_clips, [dest], 1)
            source = sources[0]
            duration = float(source.duration)
            if duration > settings.max_clip_duration_seconds + 0.05:
                raise MediaError(
                    f"Клип длится {duration:.1f} c — больше лимита "
                    f"{settings.max_clip_duration_seconds} c."
                )
        except Exception as exc:
            dest.unlink(missing_ok=True)
            await message.answer(
                f"⚠️ Файл не подошёл: {escape(str(exc))}",
                reply_markup=keyboards.clips_keyboard(),
            )
            return

        clips.append(
            {
                "file": filename,
                "name": str(upload.get("file_name") or filename),
                "duration": round(duration, 3),
                "size_bytes": dest.stat().st_size,
                "width": source.info.width,
                "height": source.info.height,
            }
        )
        await state.update_data(clips=clips)
    await message.answer(
        texts.clips_status_text(clips, settings.max_clips),
        reply_markup=keyboards.clips_keyboard(),
    )


async def msg_clips_hint(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("draft_id"):
        await message.answer("Сессия устарела. Нажмите /new, чтобы начать заново.")
        return
    await message.answer(
        "Пришлите видеофайл (MP4, MOV, MKV, WEBM, AVI, M4V) или нажмите «✅ Готово».",
        reply_markup=keyboards.clips_keyboard(),
    )


# --------------------------------------------------------------------------- music uploads
async def msg_music_upload(
    message: Message,
    state: FSMContext,
    settings: Settings,
    job_storage: JobStorage,
    bot: Bot,
) -> None:
    uid = _uid(message)
    async with _user_lock(uid):
        data = await state.get_data()
        draft_id = data.get("draft_id")
        if not draft_id:
            await message.answer("Сессия устарела. Нажмите /new, чтобы начать заново.")
            return
        upload = _audio_upload(message)
        if upload is None:
            await message.answer(
                "⚠️ Это не аудиофайл. Пришлите музыку (MP3, WAV, OGG, M4A, FLAC) "
                "или нажмите «⏭ Без музыки».",
                reply_markup=keyboards.music_keyboard(),
            )
            return

        await _send_chat_action(bot, message.chat.id, ChatAction.UPLOAD_DOCUMENT)
        filename = f"music{upload['ext']}"
        draft_dir = job_storage.draft_dir(uid, str(draft_id))
        old_music = data.get("music") or None
        # Скачиваем во временный файл: прежняя музыка остаётся целой, если новая не подойдёт.
        temp_dest = draft_dir / f"upload_music{upload['ext']}"
        temp_dest.unlink(missing_ok=True)

        ok, error = await _download_to(
            bot,
            str(upload["file_id"]),
            temp_dest,
            upload.get("file_size"),
            settings.telegram_max_upload_mb,
        )
        if not ok:
            await message.answer(
                f"⚠️ {escape(error or 'Не удалось загрузить файл')}",
                reply_markup=keyboards.music_keyboard(),
            )
            return

        try:
            info = await asyncio.to_thread(probe_media, temp_dest)
            if not info.has_audio or not info.duration or info.duration <= 0:
                raise MediaError("В файле не найден аудиопоток.")
            duration = float(info.duration)
        except Exception as exc:
            temp_dest.unlink(missing_ok=True)
            await message.answer(
                f"⚠️ Файл не подошёл: {escape(str(exc))}",
                reply_markup=keyboards.music_keyboard(),
            )
            return

        if old_music and old_music.get("file") and old_music["file"] != filename:
            (draft_dir / Path(str(old_music["file"])).name).unlink(missing_ok=True)
        dest = draft_dir / filename
        temp_dest.replace(dest)
        music = {
            "file": filename,
            "name": str(upload.get("file_name") or filename),
            "duration": round(duration, 3),
            "size_bytes": dest.stat().st_size,
        }
        await state.update_data(music=music)
        await state.set_state(FlowStates.confirm)
        data = await state.get_data()
    await message.answer(texts.confirm_text(data), reply_markup=keyboards.confirm_keyboard())


async def msg_music_hint(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("draft_id"):
        await message.answer("Сессия устарела. Нажмите /new, чтобы начать заново.")
        return
    await message.answer(
        "Пришлите музыку (MP3, WAV, OGG, M4A, FLAC) или нажмите «⏭ Без музыки».",
        reply_markup=keyboards.music_keyboard(),
    )


async def msg_confirm_hint(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("draft_id"):
        await message.answer("Сессия устарела. Нажмите /new, чтобы начать заново.")
        return
    await message.answer(
        "Нажмите «🚀 Запустить монтаж» под сообщением с параметрами, "
        "либо /cancel, чтобы отменить.",
        reply_markup=keyboards.confirm_keyboard(),
    )


def build_router() -> Router:
    """Создаёт новый Router с обработчиками.

    Новый экземпляр на каждый Dispatcher нужен, чтобы aiogram не запрещал
    повторное подключение одного и того же Router (например, в тестах).
    """
    r = Router(name="fragflow")

    # Команды
    r.message.register(cmd_start, CommandStart())
    r.message.register(cmd_new, Command("new"))
    r.message.register(cmd_app, Command("app"))
    r.message.register(cmd_help, Command("help"))
    r.message.register(cmd_status, Command("status"))
    r.message.register(cmd_cancel, Command("cancel"))

    # Меню
    r.callback_query.register(cb_menu_home, F.data == "menu:home")
    r.callback_query.register(cb_menu_help, F.data == "menu:help")
    r.callback_query.register(cb_menu_create, F.data == "menu:create")

    # Мастер
    r.callback_query.register(cb_flow_game, F.data.startswith("flow:game:"))
    r.callback_query.register(cb_flow_style, F.data.startswith("flow:style:"))
    r.callback_query.register(cb_flow_duration, F.data.startswith("flow:duration:"))
    r.callback_query.register(cb_flow_format, F.data.startswith("flow:format:"))
    r.callback_query.register(cb_clips_clear, F.data == "clips:clear")
    r.callback_query.register(cb_clips_done, F.data == "clips:done")
    r.callback_query.register(cb_music_skip, F.data == "music:skip")
    r.callback_query.register(cb_flow_cancel, F.data == "flow:cancel")
    r.callback_query.register(cb_job_start, F.data == "job:start")
    r.callback_query.register(cb_job_cancel, F.data.startswith("job:cancel:"))
    r.callback_query.register(cb_unknown)

    # Загрузки: сначала конкретные обработчики, затем подсказки для остальных сообщений.
    r.message.register(msg_clip_upload, FlowStates.clips, F.video | F.animation | F.document)
    r.message.register(msg_clips_hint, FlowStates.clips)
    r.message.register(msg_music_upload, FlowStates.music, F.audio | F.document)
    r.message.register(msg_music_hint, FlowStates.music)
    r.message.register(msg_confirm_hint, FlowStates.confirm)
    return r
