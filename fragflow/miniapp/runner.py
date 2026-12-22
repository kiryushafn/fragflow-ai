from __future__ import annotations

import asyncio
from typing import Any

import aiogram
from aiohttp import web

from fragflow.bot.jobs import BotRenderManager
from fragflow.bot.runtime import build_dispatcher, configure_bot_ui, create_bot
from fragflow.core.config import Settings, get_settings
from fragflow.core.exceptions import FragflowError
from fragflow.core.logging import get_logger, setup_logging

from .drafts import DraftManager
from .server import create_app, is_https_url, public_host_port

logger = get_logger(__name__)


class MiniAppConfigError(FragflowError):
    """Ошибка конфигурации Telegram Mini App."""


def check_miniapp_config(settings: Settings | None = None) -> dict[str, Any]:
    """Безопасная проверка конфигурации Mini App (без токена и сетевых запросов)."""
    settings = settings or get_settings()
    token = (settings.telegram_bot_token or "").strip()
    token_ok = bool(token)
    mode_ok = settings.telegram_mode == "polling"
    host = (settings.miniapp_host or "").strip()
    host_ok = bool(host)
    port = int(settings.miniapp_port) if settings.miniapp_port is not None else 0
    port_ok = 1 <= port <= 65535
    public_url = (settings.miniapp_public_url or "").strip()
    public_url_ok = (not public_url) or is_https_url(public_url)
    limits_ok = settings.telegram_max_upload_mb > 0 and settings.telegram_max_send_mb > 0
    ok = token_ok and mode_ok and host_ok and port_ok and public_url_ok and limits_ok
    return {
        "ok": ok,
        "token_configured": token_ok,
        "mode": settings.telegram_mode,
        "mode_supported": mode_ok,
        "host": host,
        "port": port,
        "local_url": public_host_port(settings) if host and port_ok else None,
        "public_url": public_url or None,
        "public_url_https": is_https_url(public_url) if public_url else None,
        "public_url_valid": public_url_ok,
        "dev_mode": bool(settings.miniapp_dev_mode),
        "max_upload_mb": settings.telegram_max_upload_mb,
        "max_send_mb": settings.telegram_max_send_mb,
        "max_clips": settings.max_clips,
        "max_clip_duration_seconds": settings.max_clip_duration_seconds,
        "max_output_duration_seconds": settings.max_output_duration_seconds,
        "max_parallel_renders": settings.max_parallel_renders,
        "draft_ttl_hours": settings.miniapp_draft_ttl_hours,
        "storage_dir": str(settings.storage_path),
        "aiogram_version": aiogram.__version__,
    }


def _validate_miniapp_settings(settings: Settings) -> None:
    token = (settings.telegram_bot_token or "").strip()
    if not token:
        raise MiniAppConfigError(
            "TELEGRAM_BOT_TOKEN не задан. Скопируйте .env.example в .env и укажите токен бота "
            "от @BotFather, затем перезапустите команду."
        )
    if settings.telegram_mode != "polling":
        raise MiniAppConfigError(
            f"Режим TELEGRAM_MODE={settings.telegram_mode!r} пока не поддерживается. "
            "Используйте TELEGRAM_MODE=polling."
        )
    if not (settings.miniapp_host or "").strip():
        raise MiniAppConfigError("MINIAPP_HOST не задан.")
    if not (1 <= int(settings.miniapp_port) <= 65535):
        raise MiniAppConfigError("MINIAPP_PORT должен быть в диапазоне 1..65535.")
    public_url = (settings.miniapp_public_url or "").strip()
    if public_url and not is_https_url(public_url):
        raise MiniAppConfigError(
            "MINIAPP_PUBLIC_URL должен быть публичным HTTPS-адресом (Telegram открывает Mini App только по HTTPS). "
            "Например: https://xxxx.trycloudflare.com"
        )
    if settings.telegram_max_upload_mb <= 0 or settings.telegram_max_send_mb <= 0:
        raise MiniAppConfigError(
            "Лимиты TELEGRAM_MAX_UPLOAD_MB и TELEGRAM_MAX_SEND_MB должны быть положительными."
        )


async def _run_miniapp_async(settings: Settings) -> None:
    bot = create_bot(settings)
    dp = build_dispatcher(settings)
    manager: BotRenderManager = dp["render_manager"]
    manager.bind_bot(bot)
    storage = dp["job_storage"]
    storage.ensure()
    drafts = DraftManager(settings, storage)
    app = create_app(settings, storage, manager, draft_manager=drafts)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, settings.miniapp_host, int(settings.miniapp_port))
    try:
        await site.start()
    except OSError as exc:
        await runner.cleanup()
        await bot.session.close()
        raise MiniAppConfigError(
            f"Не удалось запустить HTTP-сервер на {settings.miniapp_host}:{settings.miniapp_port}: {exc}. "
            "Проверьте, что порт свободен, или измените MINIAPP_PORT."
        ) from exc

    polling_task: asyncio.Task[Any] | None = None
    try:
        try:
            await configure_bot_ui(bot, settings)
        except Exception as exc:  # меню/команды не должны мешать запуску Mini App
            logger.warning("Не удалось настроить команды и кнопку меню бота: %s", exc)

        local_url = public_host_port(settings)
        public_url = (settings.miniapp_public_url or "").strip()
        logger.info(
            "FRAGFLOW Mini App запущен: локально %s (aiogram %s, лимиты: загрузка %s МБ, отправка %s МБ)",
            local_url,
            aiogram.__version__,
            settings.telegram_max_upload_mb,
            settings.telegram_max_send_mb,
        )
        if public_url:
            logger.info("Публичный адрес Mini App (кнопка меню и /app): %s", public_url)
        else:
            logger.info(
                "MINIAPP_PUBLIC_URL не задан: приложение доступно локально по %s. "
                "Для открытия из Telegram поднимите HTTPS-туннель и укажите MINIAPP_PUBLIC_URL.",
                local_url,
            )
        if settings.miniapp_dev_mode:
            logger.warning(
                "Mini App запущен в dev-режиме (X-Dev-User-Id с localhost). "
                "Не используйте dev-режим для публичного доступа."
            )

        polling_task = asyncio.create_task(
            dp.start_polling(
                bot,
                allowed_updates=dp.resolve_used_update_types(),
                close_bot_session=False,
                handle_signals=False,
            ),
            name="fragflow-bot-polling",
        )
        # Сервер и polling работают одновременно; если polling упадёт, сервер будет остановлен.
        await polling_task
    finally:
        if polling_task is not None and not polling_task.done():
            try:
                await dp.stop_polling()
            except Exception:
                logger.debug("stop_polling завершился с ошибкой", exc_info=True)
            try:
                await asyncio.wait_for(asyncio.shield(polling_task), timeout=15.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                polling_task.cancel()
                await asyncio.gather(polling_task, return_exceptions=True)
            except Exception:
                logger.debug("polling завершился с ошибкой при остановке", exc_info=True)
        await runner.cleanup()
        await bot.session.close()
        logger.info("FRAGFLOW Mini App остановлен")


def run_miniapp(settings: Settings | None = None) -> None:
    """Запускает Telegram-бота (polling) и HTTP-сервер Mini App (блокирующий вызов)."""
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    _validate_miniapp_settings(settings)
    settings.ensure_dirs()
    try:
        asyncio.run(_run_miniapp_async(settings))
    except KeyboardInterrupt:
        logger.info("FRAGFLOW Mini App остановлен пользователем")
