from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from aiohttp import web

from fragflow.bot.constants import (
    DURATION_OPTIONS,
    FORMAT_OPTIONS,
    DEFAULT_FPS,
    GAME_LABELS,
    STYLE_LABELS,
)
from fragflow.bot.jobs import BotRenderManager, RenderJob
from fragflow.bot.storage import JobStorage
from fragflow.core.config import Settings
from fragflow.core.logging import get_logger

from .auth import InitDataError, MiniAppUser, validate_init_data
from .drafts import Draft, DraftManager
from .errors import MiniAppError

logger = get_logger(__name__)

CLEANUP_INTERVAL_SECONDS = 600
JSON_LIMIT_BYTES = 64 * 1024
LOOPBACK_REMOTES = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

RESULT_KEYS = (
    "duration",
    "width",
    "height",
    "fps",
    "game",
    "style",
    "segments",
    "size_bytes",
    "warnings",
)

SETTINGS_KEY = web.AppKey("settings", Settings)
STORAGE_KEY = web.AppKey("storage", JobStorage)
MANAGER_KEY = web.AppKey("manager", BotRenderManager)
DRAFTS_KEY = web.AppKey("drafts", DraftManager)
STATIC_DIR_KEY = web.AppKey("static_dir", Path)
DEV_MODE_KEY = web.AppKey("dev_mode", bool)
CLEANUP_TASK_KEY = web.AppKey("cleanup_task", asyncio.Task)
USER_KEY = web.RequestKey("user", MiniAppUser)


def _json(data: dict[str, Any], status: int = 200) -> web.Response:
    return web.json_response(
        data,
        status=status,
        dumps=lambda value: json.dumps(value, ensure_ascii=False),
    )


def _error(message: str, status: int) -> web.Response:
    return _json({"ok": False, "error": message}, status=status)


def _is_loopback(remote: str | None) -> bool:
    return (remote or "") in LOOPBACK_REMOTES


def _serialize_job(job: RenderJob) -> dict[str, Any]:
    result = job.result or {}
    has_video = False
    size_bytes = 0
    if job.status == "done" and job.output_path:
        output = Path(job.output_path)
        try:
            if output.is_file() and output.stat().st_size > 0:
                has_video = True
                size_bytes = output.stat().st_size
        except OSError:
            has_video = False
    result_view: dict[str, Any] = {}
    for key in RESULT_KEYS:
        if key in result:
            result_view[key] = result[key]
    if has_video and not result_view.get("size_bytes"):
        result_view["size_bytes"] = size_bytes
    request = job.request
    return {
        "job_id": job.job_id,
        "status": job.status,
        "progress": round(float(job.progress), 3),
        "stage": job.stage,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "error": job.error,
        "send_to_chat": bool(job.send_to_chat),
        "sent_to_chat": bool(job.sent_to_chat),
        "send_pending": bool(job.send_in_progress and not job.sent_to_chat),
        "has_video": has_video,
        "video_url": f"/api/jobs/{job.job_id}/video" if has_video else None,
        "result": result_view or None,
        "request": {
            "game": request.game,
            "style": request.style,
            "duration": request.duration,
            "format": request.format,
            "width": request.width,
            "height": request.height,
            "fps": request.fps,
            "seed": request.seed,
            "clips": len(request.clips),
            "has_music": bool(request.music),
        },
    }


def _serialize_draft(draft: Draft, settings: Settings) -> dict[str, Any]:
    return draft.to_dict(settings)


def _owned_job(manager: BotRenderManager, job_id: str, user_id: int) -> RenderJob:
    job = manager.get_job(str(job_id))
    if job is None or int(job.user_id) != int(user_id):
        raise MiniAppError("Задача не найдена.", status=404)
    return job


async def _read_json(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        raw = await request.read()
    except web.HTTPRequestEntityTooLarge as exc:
        raise MiniAppError("Запрос слишком большой.", status=413) from exc
    if not raw.strip():
        return {}
    if len(raw) > JSON_LIMIT_BYTES:
        raise MiniAppError("Слишком большой JSON-запрос.", status=413)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise MiniAppError("Некорректный JSON в запросе.") from exc
    if not isinstance(data, dict):
        raise MiniAppError("Ожидался JSON-объект.")
    return data


async def _multipart_file(request: web.Request) -> tuple[Any, str, str | None]:
    """Возвращает (поток части, имя файла, MIME) из поля ``file``."""
    content_type = (request.content_type or "").lower()
    if not content_type.startswith("multipart/"):
        raise MiniAppError("Файл нужно отправить как multipart/form-data (поле file).")
    try:
        reader = await request.multipart()
    except Exception as exc:
        raise MiniAppError("Не удалось разобрать multipart-запрос.") from exc
    while True:
        part = await reader.next()
        if part is None:
            break
        filename = getattr(part, "filename", None)
        if getattr(part, "name", None) == "file" and filename:
            return part, filename, part.headers.get("Content-Type")
        # Не наша часть — дочитываем, чтобы освободить поток.
        while await part.read():
            pass
    raise MiniAppError("Не передан файл (ожидается поле file).")


# --------------------------------------------------------------------------- middlewares
@web.middleware
async def errors_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        return await handler(request)
    except MiniAppError as exc:
        return _error(exc.message, exc.status)
    except web.HTTPRequestEntityTooLarge:
        limit_mb = int(request.app[SETTINGS_KEY].telegram_max_upload_mb)
        return _error(
            f"Файл слишком большой: превышен лимит загрузки {limit_mb} МБ.",
            status=413,
        )
    except web.HTTPException as exc:
        if request.path.startswith("/api/"):
            return _error(exc.reason or "Ошибка запроса.", status=exc.status)
        raise
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Mini App: необработанная ошибка на %s %s", request.method, request.path)
        return _error("Внутренняя ошибка сервера. Попробуйте ещё раз.", status=500)


def _authenticate(request: web.Request) -> MiniAppUser:
    settings: Settings = request.app[SETTINGS_KEY]
    dev_mode: bool = bool(request.app[DEV_MODE_KEY])
    token = (settings.telegram_bot_token or "").strip()

    raw = request.headers.get("X-Telegram-Init-Data", "").strip()
    if not raw:
        authz = request.headers.get("Authorization", "").strip()
        if authz.lower().startswith("tma "):
            raw = authz[4:].strip()
    if not raw:
        raw = request.query.get("init_data", "").strip()

    if raw:
        return validate_init_data(
            raw,
            token,
            max_age_seconds=int(settings.miniapp_init_data_max_age_seconds),
        )

    if dev_mode:
        if not _is_loopback(request.remote):
            raise InitDataError(
                "Dev-режим Mini App разрешён только с localhost. Откройте приложение через Telegram."
            )
        raw_id = (request.headers.get("X-Dev-User-Id") or request.query.get("dev_user") or "").strip()
        if raw_id:
            try:
                user_id = int(raw_id)
            except ValueError as exc:
                raise MiniAppError("Некорректный X-Dev-User-Id.", status=400) from exc
            if user_id <= 0:
                raise MiniAppError("X-Dev-User-Id должен быть положительным.", status=400)
            display = request.query.get("dev_name") or "Dev"
            return MiniAppUser(id=user_id, first_name=display)
    raise InitDataError("Откройте приложение через Telegram: нет данных авторизации.")


@web.middleware
async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    path = request.path
    if path.startswith("/api/") and path != "/api/health":
        request[USER_KEY] = _authenticate(request)
    return await handler(request)


# --------------------------------------------------------------------------- handlers
async def handle_index(request: web.Request) -> web.StreamResponse:
    index = request.app[STATIC_DIR_KEY] / "index.html"
    if not index.is_file():
        return web.Response(status=503, text="Интерфейс Mini App не установлен.")
    return web.FileResponse(index, headers={"Cache-Control": "no-cache"})


async def handle_health(request: web.Request) -> web.Response:
    return _json({"ok": True, "service": "fragflow-miniapp"})


async def handle_config(request: web.Request) -> web.Response:
    settings: Settings = request.app[SETTINGS_KEY]
    data: dict[str, Any] = request[USER_KEY].to_dict()
    return _json(
        {
            "ok": True,
            "games": [{"code": code, "label": label} for code, label in GAME_LABELS.items()],
            "styles": [{"code": code, "label": label} for code, label in STYLE_LABELS.items()],
            "durations": list(DURATION_OPTIONS),
            "formats": [
                {"code": code, "label": label, "width": width, "height": height}
                for code, (label, width, height) in FORMAT_OPTIONS.items()
            ],
            "fps": DEFAULT_FPS,
            "limits": {
                "max_clips": settings.max_clips,
                "max_clip_duration_seconds": settings.max_clip_duration_seconds,
                "max_output_duration_seconds": settings.max_output_duration_seconds,
                "max_upload_mb": settings.telegram_max_upload_mb,
                "max_send_mb": settings.telegram_max_send_mb,
                "max_parallel_renders": settings.max_parallel_renders,
                "draft_ttl_hours": settings.miniapp_draft_ttl_hours,
            },
            "dev_mode": bool(request.app[DEV_MODE_KEY]),
            "public_url": bool((settings.miniapp_public_url or "").strip()),
            "user": data,
        }
    )


async def handle_me(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    active = manager.active_job(user.id)
    return _json(
        {
            "ok": True,
            "user": user.to_dict(),
            "display_name": user.display_name,
            "active_job": _serialize_job(active) if active is not None else None,
        }
    )


async def handle_jobs(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    active_flag = (request.query.get("active") or "").strip().lower()
    if active_flag in {"1", "true", "yes"}:
        active = manager.active_job(user.id)
        return _json({"ok": True, "job": _serialize_job(active) if active is not None else None})
    try:
        limit = int(request.query.get("limit") or 10)
    except ValueError:
        limit = 10
    limit = max(1, min(50, limit))
    jobs = [_serialize_job(job) for job in manager.list_jobs(user.id, limit)]
    return _json({"ok": True, "jobs": jobs})


async def handle_job_get(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    job = _owned_job(manager, request.match_info["job_id"], user.id)
    return _json({"ok": True, "job": _serialize_job(job)})


async def handle_job_cancel(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    job = _owned_job(manager, request.match_info["job_id"], user.id)
    status = await manager.cancel_job(job.job_id, user.id)
    if status == "not_found":
        raise MiniAppError("Задача не найдена.", status=404)
    return _json({"ok": True, "status": status, "job": _serialize_job(job)})


async def handle_job_send(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    job = _owned_job(manager, request.match_info["job_id"], user.id)
    if job.status != "done" or not job.result:
        raise MiniAppError("Ролик ещё не готов.", status=409)
    output = Path(job.output_path or "")
    if not output.is_file() or output.stat().st_size == 0:
        raise MiniAppError("Файл результата не найден.", status=404)
    limit_mb = int(settings.telegram_max_send_mb)
    size_mb = output.stat().st_size / (1024 * 1024)
    if size_mb > limit_mb:
        raise MiniAppError(
            f"Ролик весит {size_mb:.1f} МБ — больше лимита отправки Telegram ({limit_mb} МБ).",
            status=413,
        )
    sent = await manager.send_result_to_chat(job.job_id, user.id)
    if not sent:
        raise MiniAppError(
            "Не удалось отправить ролик в чат. Проверьте, что бот не заблокирован и лимиты Telegram соблюдены.",
            status=502,
        )
    return _json({"ok": True, "sent_to_chat": True, "job": _serialize_job(job)})


async def handle_job_video(request: web.Request) -> web.StreamResponse:
    user: MiniAppUser = request[USER_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    job = _owned_job(manager, request.match_info["job_id"], user.id)
    if job.status != "done" or not job.output_path:
        raise MiniAppError("Ролик ещё не готов.", status=409)
    output = Path(job.output_path)
    if not output.is_file() or output.stat().st_size == 0:
        raise MiniAppError("Файл результата не найден.", status=404)
    return web.FileResponse(
        output,
        headers={
            "Content-Disposition": f'inline; filename="fragflow_{job.job_id}.mp4"',
            "Cache-Control": "no-store",
        },
    )


async def handle_draft_create(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    data = await _read_json(request)
    draft = await drafts.create(user.id, data)
    settings: Settings = request.app[SETTINGS_KEY]
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)}, status=201)


async def handle_draft_get(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    draft = await drafts.get(user.id, request.match_info["draft_id"])
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)})


async def handle_draft_update(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    data = await _read_json(request)
    draft = await drafts.update(user.id, request.match_info["draft_id"], data)
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)})


async def handle_draft_delete(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    await drafts.delete(user.id, request.match_info["draft_id"])
    return _json({"ok": True})


async def handle_clip_upload(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    # Проверяем черновик до чтения тела: чужой/устаревший id не должен принимать файл.
    await drafts.get(user.id, request.match_info["draft_id"])
    reader, filename, content_type = await _multipart_file(request)
    draft = await drafts.add_clip(
        user.id,
        request.match_info["draft_id"],
        filename,
        content_type,
        reader,
    )
    logger.info(
        "Mini App: загружен клип %s в черновик %s (user=%s, всего клипов: %s)",
        filename,
        draft.draft_id,
        user.id,
        len(draft.clips),
    )
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)}, status=201)


async def handle_clip_delete(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    try:
        index = int(request.match_info["index"])
    except ValueError as exc:
        raise MiniAppError("Некорректный номер клипа.") from exc
    draft = await drafts.remove_clip(user.id, request.match_info["draft_id"], index)
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)})


async def handle_music_upload(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    await drafts.get(user.id, request.match_info["draft_id"])
    reader, filename, content_type = await _multipart_file(request)
    draft = await drafts.set_music(
        user.id,
        request.match_info["draft_id"],
        filename,
        content_type,
        reader,
    )
    logger.info(
        "Mini App: загружена музыка %s в черновик %s (user=%s)",
        draft.music.name if draft.music else filename,
        draft.draft_id,
        user.id,
    )
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)}, status=201)


async def handle_music_delete(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    settings: Settings = request.app[SETTINGS_KEY]
    draft = await drafts.remove_music(user.id, request.match_info["draft_id"])
    return _json({"ok": True, "draft": _serialize_draft(draft, settings)})


async def handle_draft_start(request: web.Request) -> web.Response:
    user: MiniAppUser = request[USER_KEY]
    drafts: DraftManager = request.app[DRAFTS_KEY]
    manager: BotRenderManager = request.app[MANAGER_KEY]
    data = await _read_json(request)
    send_to_chat = data.get("send_to_chat", True)
    if not isinstance(send_to_chat, bool):
        raise MiniAppError("Поле send_to_chat должно быть true или false.")
    job = await drafts.start(
        user.id,
        request.match_info["draft_id"],
        manager,
        send_to_chat=send_to_chat,
    )
    logger.info("Mini App: задача %s запущена (user=%s)", job.job_id, user.id)
    return _json({"ok": True, "job": _serialize_job(job)}, status=201)


async def handle_api_not_found(request: web.Request) -> web.Response:
    return _error("Метод API не найден.", status=404)


# --------------------------------------------------------------------------- lifecycle
async def _cleanup_loop(app: web.Application) -> None:
    drafts: DraftManager = app[DRAFTS_KEY]
    try:
        while True:
            await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
            try:
                removed = drafts.cleanup_expired()
                if removed:
                    logger.info("Mini App: удалено устаревших черновиков: %s", removed)
            except Exception:  # фоновая уборка не должна падать
                logger.exception("Mini App: ошибка очистки черновиков")
    except asyncio.CancelledError:
        raise


async def _on_startup(app: web.Application) -> None:
    app[CLEANUP_TASK_KEY] = asyncio.create_task(_cleanup_loop(app), name="fragflow-miniapp-cleanup")


async def _on_response_prepare(request: web.Request, response: web.StreamResponse) -> None:
    # Статика небольшая: пусть WebView перепроверяет её (ETag/Last-Modified),
    # чтобы после обновления сервера не залипали старые app.js/styles.css.
    if request.path.startswith("/static/") and "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-cache"


async def _on_cleanup(app: web.Application) -> None:
    task: asyncio.Task[Any] | None = app.get(CLEANUP_TASK_KEY)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# --------------------------------------------------------------------------- app factory
def create_app(
    settings: Settings,
    storage: JobStorage,
    manager: BotRenderManager,
    *,
    static_dir: str | Path | None = None,
    dev_mode: bool | None = None,
    draft_manager: DraftManager | None = None,
) -> web.Application:
    static_path = Path(static_dir) if static_dir is not None else Path(__file__).resolve().parent / "static"
    dev = bool(settings.miniapp_dev_mode) if dev_mode is None else bool(dev_mode)
    drafts = draft_manager or DraftManager(settings, storage)

    max_bytes = max(1, int(settings.telegram_max_upload_mb)) * 1024 * 1024 + 2 * 1024 * 1024
    app = web.Application(
        middlewares=[errors_middleware, auth_middleware],
        client_max_size=max_bytes,
    )
    app[SETTINGS_KEY] = settings
    app[STORAGE_KEY] = storage
    app[MANAGER_KEY] = manager
    app[DRAFTS_KEY] = drafts
    app[STATIC_DIR_KEY] = static_path
    app[DEV_MODE_KEY] = dev
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    app.on_response_prepare.append(_on_response_prepare)

    app.router.add_get("/", handle_index)
    if static_path.is_dir():
        app.router.add_static("/static/", static_path, name="static", show_index=False)

    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/config", handle_config)
    app.router.add_get("/api/me", handle_me)
    app.router.add_get("/api/jobs", handle_jobs)
    app.router.add_get("/api/jobs/{job_id}", handle_job_get)
    app.router.add_post("/api/jobs/{job_id}/cancel", handle_job_cancel)
    app.router.add_post("/api/jobs/{job_id}/send", handle_job_send)
    app.router.add_get("/api/jobs/{job_id}/video", handle_job_video)

    app.router.add_post("/api/drafts", handle_draft_create)
    app.router.add_get("/api/drafts/{draft_id}", handle_draft_get)
    app.router.add_patch("/api/drafts/{draft_id}", handle_draft_update)
    app.router.add_delete("/api/drafts/{draft_id}", handle_draft_delete)
    app.router.add_post("/api/drafts/{draft_id}/clips", handle_clip_upload)
    app.router.add_delete("/api/drafts/{draft_id}/clips/{index}", handle_clip_delete)
    app.router.add_post("/api/drafts/{draft_id}/music", handle_music_upload)
    app.router.add_delete("/api/drafts/{draft_id}/music", handle_music_delete)
    app.router.add_post("/api/drafts/{draft_id}/start", handle_draft_start)

    app.router.add_route("*", "/api/{tail:.*}", handle_api_not_found)

    if dev and (settings.miniapp_public_url or "").strip():
        logger.warning(
            "Mini App: MINIAPP_DEV_MODE=true при заданном публичном URL — "
            "dev-заголовок работает с localhost (включая туннель). Выключите dev-режим для публичного доступа."
        )
    return app


def public_host_port(settings: Settings) -> str:
    """Локальный URL сервера Mini App (для логов и проверок)."""
    host = (settings.miniapp_host or "127.0.0.1").strip()
    if host in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    return f"http://{host}:{int(settings.miniapp_port)}"


def is_https_url(url: str | None) -> bool:
    parsed = urlparse((url or "").strip())
    return parsed.scheme == "https" and bool(parsed.netloc)
