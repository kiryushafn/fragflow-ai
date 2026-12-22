from __future__ import annotations

import asyncio
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from fragflow.bot.constants import (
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
from fragflow.bot.jobs import ActiveJobError, BotRenderManager, RenderJob
from fragflow.bot.storage import JobStorage
from fragflow.core.config import Settings
from fragflow.core.exceptions import MediaError
from fragflow.core.logging import get_logger
from fragflow.engine.media.ingest import load_clips
from fragflow.engine.media.probe import probe_media
from fragflow.engine.pipeline import MontageRequest

from .errors import MiniAppError

logger = get_logger(__name__)

CHUNK_SIZE = 256 * 1024
DEFAULT_GAME = "cs2" if "cs2" in GAME_LABELS else next(iter(GAME_LABELS))


class UploadReader(Protocol):
    async def read_chunk(self, size: int = CHUNK_SIZE) -> bytes: ...


@dataclass
class ClipEntry:
    file: str
    name: str
    duration: float
    width: int
    height: int
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "name": self.name,
            "duration": self.duration,
            "width": self.width,
            "height": self.height,
            "size_bytes": self.size_bytes,
        }


@dataclass
class MusicEntry:
    file: str
    name: str
    duration: float
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "name": self.name,
            "duration": self.duration,
            "size_bytes": self.size_bytes,
        }


@dataclass
class Draft:
    draft_id: str
    user_id: int
    game: str = DEFAULT_GAME
    style: str = "clean"
    duration: int = 30
    format: str = "16:9"
    clips: list[ClipEntry] = field(default_factory=list)
    music: MusicEntry | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def touch(self) -> None:
        self.updated_at = time.time()

    @property
    def total_duration(self) -> float:
        return sum(float(c.duration) for c in self.clips)

    def to_dict(self, settings: Settings) -> dict[str, Any]:
        width, height = format_resolution(self.format)
        return {
            "draft_id": self.draft_id,
            "user_id": self.user_id,
            "game": self.game,
            "style": self.style,
            "duration": self.duration,
            "format": self.format,
            "width": width,
            "height": height,
            "clips": [c.to_dict() for c in self.clips],
            "music": self.music.to_dict() if self.music else None,
            "total_duration": round(self.total_duration, 3),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _validate_options(options: dict[str, Any], *, partial: bool) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    if "game" in options and options["game"] is not None:
        game = str(options["game"])
        if game not in GAME_LABELS:
            raise MiniAppError("Неизвестная игра.")
        cleaned["game"] = game
    if "style" in options and options["style"] is not None:
        style = str(options["style"])
        if style not in STYLE_LABELS:
            raise MiniAppError("Неизвестный стиль.")
        cleaned["style"] = style
    if "duration" in options and options["duration"] is not None:
        raw = options["duration"]
        if isinstance(raw, bool):
            raise MiniAppError("Недопустимая длительность.")
        try:
            duration = int(raw)
        except (TypeError, ValueError) as exc:
            raise MiniAppError("Недопустимая длительность.") from exc
        if duration not in DURATION_OPTIONS:
            raise MiniAppError(f"Длительность должна быть одной из: {', '.join(map(str, DURATION_OPTIONS))} c.")
        cleaned["duration"] = duration
    if "format" in options and options["format"] is not None:
        fmt = str(options["format"])
        if fmt not in FORMAT_OPTIONS:
            raise MiniAppError("Неизвестный формат кадра.")
        cleaned["format"] = fmt
    if not partial and not cleaned:
        return cleaned
    return cleaned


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


def _looks_like_video(name: str | None, mime: str | None) -> bool:
    ext = Path(name or "").suffix.lower()
    return ext in VIDEO_EXTENSIONS or (mime or "").lower().startswith("video/")


def _looks_like_audio(name: str | None, mime: str | None) -> bool:
    ext = Path(name or "").suffix.lower()
    return ext in AUDIO_EXTENSIONS or (mime or "").lower().startswith("audio/")


def _clip_index(filename: str) -> int:
    stem = Path(filename).stem
    parts = stem.split("_")
    if len(parts) >= 2 and parts[1].isdigit():
        return int(parts[1])
    return 0


async def _save_upload(reader: UploadReader, dest: Path, limit_bytes: int, limit_mb: int) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    try:
        with dest.open("wb") as fh:
            while True:
                chunk = await reader.read_chunk(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit_bytes:
                    raise MiniAppError(
                        f"Файл слишком большой: больше {limit_mb} МБ (лимит загрузки).",
                        status=413,
                    )
                fh.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    if size == 0:
        dest.unlink(missing_ok=True)
        raise MiniAppError("Файл пустой.")
    return size


class DraftManager:
    """Черновики Mini App: параметры, загруженные клипы и музыка.

    Файлы лежат в том же хранилище, что и у бота (``drafts/<user_id>/<draft_id>/``),
    поэтому запуск задачи переиспользует ``JobStorage.prepare_job_sources`` и общий
    ``BotRenderManager``. Изменения черновика одного пользователя сериализуются
    per-user asyncio.Lock (загрузки могут прийти параллельно).
    """

    def __init__(self, settings: Settings, storage: JobStorage) -> None:
        self.settings = settings
        self.storage = storage
        self._drafts: dict[tuple[int, str], Draft] = {}
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[int, asyncio.Lock]] = (
            weakref.WeakKeyDictionary()
        )

    # ------------------------------------------------------------------ locks / helpers
    def _lock(self, user_id: int) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        locks = self._locks.get(loop)
        if locks is None:
            locks = {}
            self._locks[loop] = locks
        uid = int(user_id)
        lock = locks.get(uid)
        if lock is None:
            lock = asyncio.Lock()
            locks[uid] = lock
        return lock

    def _get(self, user_id: int, draft_id: str) -> Draft:
        uid = int(user_id)
        draft = self._drafts.get((uid, str(draft_id)))
        if draft is None:
            raise MiniAppError("Черновик не найден или устарел. Начните заново.", status=404)
        ttl = max(1, int(self.settings.miniapp_draft_ttl_hours)) * 3600
        if time.time() - draft.updated_at > ttl:
            self._drop(uid, draft.draft_id)
            raise MiniAppError("Черновик устарел. Начните заново.", status=404)
        return draft

    def _drop(self, user_id: int, draft_id: str) -> None:
        self._drafts.pop((int(user_id), str(draft_id)), None)
        self.storage.cleanup_draft(int(user_id), str(draft_id))

    def cleanup_expired(self) -> int:
        ttl = max(1, int(self.settings.miniapp_draft_ttl_hours)) * 3600
        now = time.time()
        expired = [key for key, d in self._drafts.items() if now - d.updated_at > ttl]
        for uid, draft_id in expired:
            self._drop(uid, draft_id)
        return len(expired)

    # ------------------------------------------------------------------ drafts
    async def create(self, user_id: int, options: dict[str, Any] | None = None) -> Draft:
        uid = int(user_id)
        async with self._lock(uid):
            self.cleanup_expired()
            # У пользователя один активный черновик: старый удаляем вместе с файлами.
            for key in [k for k in self._drafts if k[0] == uid]:
                self._drop(key[0], key[1])
            cleaned = _validate_options(options or {}, partial=True)
            draft_id = self.storage.new_draft_id()
            draft = Draft(
                draft_id=draft_id,
                user_id=uid,
                game=cleaned.get("game", DEFAULT_GAME),
                style=cleaned.get("style", "clean"),
                duration=int(cleaned.get("duration", 30)),
                format=cleaned.get("format", "16:9"),
            )
            self._drafts[(uid, draft_id)] = draft
            return draft

    async def get(self, user_id: int, draft_id: str) -> Draft:
        return self._get(user_id, draft_id)

    async def update(self, user_id: int, draft_id: str, options: dict[str, Any]) -> Draft:
        uid = int(user_id)
        async with self._lock(uid):
            draft = self._get(uid, draft_id)
            cleaned = _validate_options(options, partial=True)
            for key, value in cleaned.items():
                setattr(draft, key, value)
            draft.touch()
            return draft

    async def delete(self, user_id: int, draft_id: str) -> None:
        uid = int(user_id)
        async with self._lock(uid):
            # Чужой/несуществующий черновик — 404, а не молчаливый успех.
            self._get(uid, draft_id)
            self._drop(uid, draft_id)

    # ------------------------------------------------------------------ uploads
    async def add_clip(
        self,
        user_id: int,
        draft_id: str,
        filename: str | None,
        content_type: str | None,
        reader: UploadReader,
    ) -> Draft:
        uid = int(user_id)
        async with self._lock(uid):
            draft = self._get(uid, draft_id)
            if len(draft.clips) >= self.settings.max_clips:
                raise MiniAppError(
                    f"Достигнут лимит: {self.settings.max_clips} клипов. Удалите лишние или запустите монтаж."
                )
            if not _looks_like_video(filename, content_type):
                raise MiniAppError(
                    "Это не видеофайл. Поддерживаются MP4, MOV, MKV, WEBM, AVI, M4V."
                )
            ext = _extension_from_name(filename, content_type, VIDEO_EXTENSIONS, ".mp4")
            draft_dir = self.storage.draft_dir(uid, draft.draft_id)
            next_index = max([_clip_index(c.file) for c in draft.clips] + [0]) + 1
            stored_name = f"clip_{next_index:03d}{ext}"
            dest = draft_dir / stored_name
            limit_bytes = int(self.settings.telegram_max_upload_mb) * 1024 * 1024
            size = await _save_upload(
                reader, dest, limit_bytes, int(self.settings.telegram_max_upload_mb)
            )
            try:
                sources = await asyncio.to_thread(load_clips, [dest], 1)
                source = sources[0]
                duration = float(source.duration)
                if duration > self.settings.max_clip_duration_seconds + 0.05:
                    raise MediaError(
                        f"Клип длится {duration:.1f} c — больше лимита "
                        f"{self.settings.max_clip_duration_seconds} c."
                    )
            except Exception as exc:
                dest.unlink(missing_ok=True)
                message = exc.message if isinstance(exc, MediaError) else str(exc)
                raise MiniAppError(f"Файл не подошёл: {message}") from exc

            draft.clips.append(
                ClipEntry(
                    file=stored_name,
                    name=Path(filename or stored_name).name,
                    duration=round(duration, 3),
                    width=int(source.info.width or 0),
                    height=int(source.info.height or 0),
                    size_bytes=size,
                )
            )
            draft.touch()
            logger.info(
                "Mini App: клип %s добавлен в черновик %s (user=%s, %.1f c)",
                stored_name,
                draft.draft_id,
                uid,
                duration,
            )
            return draft

    async def remove_clip(self, user_id: int, draft_id: str, index: int) -> Draft:
        uid = int(user_id)
        async with self._lock(uid):
            draft = self._get(uid, draft_id)
            if index < 0 or index >= len(draft.clips):
                raise MiniAppError("Клип не найден.", status=404)
            entry = draft.clips.pop(index)
            (self.storage.draft_dir(uid, draft.draft_id) / entry.file).unlink(missing_ok=True)
            draft.touch()
            return draft

    async def set_music(
        self,
        user_id: int,
        draft_id: str,
        filename: str | None,
        content_type: str | None,
        reader: UploadReader,
    ) -> Draft:
        uid = int(user_id)
        async with self._lock(uid):
            draft = self._get(uid, draft_id)
            if not _looks_like_audio(filename, content_type):
                raise MiniAppError(
                    "Это не аудиофайл. Поддерживаются MP3, WAV, OGG, M4A, FLAC."
                )
            ext = _extension_from_name(filename, content_type, AUDIO_EXTENSIONS, ".mp3")
            draft_dir = self.storage.draft_dir(uid, draft.draft_id)
            temp_dest = draft_dir / f"music_upload{ext}"
            temp_dest.unlink(missing_ok=True)
            limit_bytes = int(self.settings.telegram_max_upload_mb) * 1024 * 1024
            size = await _save_upload(
                reader, temp_dest, limit_bytes, int(self.settings.telegram_max_upload_mb)
            )
            try:
                info = await asyncio.to_thread(probe_media, temp_dest)
                if not info.has_audio or not info.duration or info.duration <= 0:
                    raise MediaError("В файле не найден аудиопоток.")
                duration = float(info.duration)
            except Exception as exc:
                temp_dest.unlink(missing_ok=True)
                message = exc.message if isinstance(exc, MediaError) else str(exc)
                raise MiniAppError(f"Файл не подошёл: {message}") from exc

            old = draft.music
            dest = draft_dir / f"music{ext}"
            temp_dest.replace(dest)
            if old is not None and old.file != dest.name:
                (draft_dir / old.file).unlink(missing_ok=True)
            draft.music = MusicEntry(
                file=dest.name,
                name=Path(filename or dest.name).name,
                duration=round(duration, 3),
                size_bytes=size,
            )
            draft.touch()
            logger.info(
                "Mini App: музыка %s добавлена в черновик %s (user=%s, %.1f c)",
                dest.name,
                draft.draft_id,
                uid,
                duration,
            )
            return draft

    async def remove_music(self, user_id: int, draft_id: str) -> Draft:
        uid = int(user_id)
        async with self._lock(uid):
            draft = self._get(uid, draft_id)
            if draft.music is not None:
                (self.storage.draft_dir(uid, draft.draft_id) / draft.music.file).unlink(missing_ok=True)
                draft.music = None
                draft.touch()
            return draft

    # ------------------------------------------------------------------ start
    async def start(
        self,
        user_id: int,
        draft_id: str,
        manager: BotRenderManager,
        *,
        send_to_chat: bool = True,
    ) -> RenderJob:
        uid = int(user_id)
        async with self._lock(uid):
            draft = self._get(uid, draft_id)
            if not draft.clips:
                raise MiniAppError("Сначала загрузите хотя бы один клип.")
            width, height = format_resolution(draft.format)
            request = MontageRequest(
                clips=[],
                music=None,
                game=draft.game,
                style=draft.style,
                duration=float(draft.duration),
                width=width,
                height=height,
                fps=DEFAULT_FPS,
                seed=DEFAULT_SEED,
                format=draft.format,
                order="auto",
                use_nvenc=self.settings.use_nvenc,
            )
            try:
                job = await manager.submit(
                    user_id=uid,
                    chat_id=uid,
                    status_message_id=None,
                    draft_id=draft.draft_id,
                    request=request,
                    clip_files=[c.file for c in draft.clips],
                    music_file=draft.music.file if draft.music else None,
                    send_to_chat=send_to_chat,
                )
            except ActiveJobError as exc:
                raise MiniAppError(str(exc), status=409) from exc
            except MiniAppError:
                raise
            except Exception as exc:
                logger.exception("Mini App: не удалось запустить задачу из черновика %s", draft.draft_id)
                self._drop(uid, draft.draft_id)
                raise MiniAppError(f"Не удалось запустить монтаж: {exc}", status=500) from exc
            self._drafts.pop((uid, draft.draft_id), None)
            return job
