from __future__ import annotations

import asyncio
from typing import Any

import aiogram
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonCommands, MenuButtonWebApp, WebAppInfo

from fragflow.core.config import Settings, get_settings
from fragflow.core.exceptions import FragflowError
from fragflow.core.logging import get_logger, setup_logging

from .handlers import build_router
from .jobs import BotRenderManager
from .storage import JobStorage

logger = get_logger(__name__)


class BotConfigError(FragflowError):
    """Ошибка конфигурации Telegram-бота."""


BOT_COMMANDS: list[tuple[str, str]] = [
    ("new", "Создать новый ролик"),
    ("app", "Открыть мини-приложение"),
    ("status", "Статус активного монтажа"),
    ("cancel", "Отменить мастер или монтаж"),
    ("help", "Справка и ограничения"),
]


def check_bot_config(settings: Settings | None = None) -> dict[str, Any]:
    """Безопасная проверка конфигурации бота (без вывода токена и сетевых запросов)."""
    settings = settings or get_settings()
    token = (settings.telegram_bot_token or "").strip()
    token_ok = bool(token)
    mode_ok = settings.telegram_mode == "polling"
    return {
        "ok": token_ok and mode_ok,
        "token_configured": token_ok,
        "mode": settings.telegram_mode,
        "mode_supported": mode_ok,
        "api_server": settings.telegram_api_server or None,
        "max_upload_mb": settings.telegram_max_upload_mb,
        "max_send_mb": settings.telegram_max_send_mb,
        "max_clips": settings.max_clips,
        "max_clip_duration_seconds": settings.max_clip_duration_seconds,
        "max_output_duration_seconds": settings.max_output_duration_seconds,
        "max_parallel_renders": settings.max_parallel_renders,
        "storage_dir": str(settings.storage_path),
        "aiogram_version": aiogram.__version__,
    }


def _validate_settings(settings: Settings) -> str:
    token = (settings.telegram_bot_token or "").strip()
    if not token:
        raise BotConfigError(
            "TELEGRAM_BOT_TOKEN не задан. Скопируйте .env.example в .env и укажите токен бота "
            "от @BotFather, затем перезапустите команду."
        )
    if settings.telegram_mode != "polling":
        raise BotConfigError(
            f"Режим TELEGRAM_MODE={settings.telegram_mode!r} пока не поддерживается. "
            "Используйте TELEGRAM_MODE=polling."
        )
    if settings.telegram_max_upload_mb <= 0 or settings.telegram_max_send_mb <= 0:
        raise BotConfigError("Лимиты TELEGRAM_MAX_UPLOAD_MB и TELEGRAM_MAX_SEND_MB должны быть положительными.")
    return token


def create_bot(settings: Settings | None = None) -> Bot:
    """Создаёт Bot с HTML parse_mode и опциональным локальным Bot API Server."""
    settings = settings or get_settings()
    token = _validate_settings(settings)
    session: AiohttpSession | None = None
    api_server = (settings.telegram_api_server or "").strip()
    if api_server:
        if not api_server.startswith(("http://", "https://")):
            raise BotConfigError("TELEGRAM_API_SERVER должен начинаться с http:// или https://")
        session = AiohttpSession(api=TelegramAPIServer.from_base(api_server))
    return Bot(
        token=token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def build_dispatcher(settings: Settings | None = None) -> Dispatcher:
    """Собирает Dispatcher, хранилище и менеджер задач. Не запускает polling и воркеры."""
    settings = settings or get_settings()
    storage = JobStorage(settings.storage_path)
    manager = BotRenderManager(settings, storage)
    dp = Dispatcher(storage=MemoryStorage())
    dp["settings"] = settings
    dp["job_storage"] = storage
    dp["render_manager"] = manager
    dp.include_router(build_router())
    dp.startup.register(manager.start)
    dp.shutdown.register(manager.shutdown)
    return dp


async def configure_bot_ui(bot: Bot, settings: Settings) -> None:
    """Настраивает команды бота и кнопку меню Mini App (если задан публичный HTTPS URL)."""
    await bot.set_my_commands(
        [BotCommand(command=command, description=description) for command, description in BOT_COMMANDS]
    )
    url = (settings.miniapp_public_url or "").strip()
    try:
        if url.startswith("https://"):
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="FRAGFLOW AI", web_app=WebAppInfo(url=url))
            )
            logger.info("Кнопка меню Mini App настроена: %s", url)
        else:
            # Чтобы после отключения туннеля не оставалась устаревшая кнопка меню.
            # Явный MenuButtonCommands (кнопка со списком команд) надёжнее, чем MenuButtonDefault:
            # Telegram применяет смену кнопки меню с задержкой, а «default» может выглядеть как «без изменений».
            await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception as exc:  # меню — не критично для запуска polling
        logger.warning("Не удалось настроить кнопку меню Mini App: %s", exc)


async def _run_bot_async(settings: Settings) -> None:
    bot = create_bot(settings)
    dp = build_dispatcher(settings)
    manager: BotRenderManager = dp["render_manager"]
    manager.bind_bot(bot)
    try:
        await configure_bot_ui(bot, settings)
        logger.info(
            "FRAGFLOW Telegram-бот запущен (polling, aiogram %s, лимиты: загрузка %s МБ, отправка %s МБ)",
            aiogram.__version__,
            settings.telegram_max_upload_mb,
            settings.telegram_max_send_mb,
        )
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            close_bot_session=False,
        )
    finally:
        await bot.session.close()


def run_bot(settings: Settings | None = None) -> None:
    """Запускает Telegram-бота в long polling (блокирующий вызов)."""
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    _validate_settings(settings)
    settings.ensure_dirs()
    try:
        asyncio.run(_run_bot_async(settings))
    except KeyboardInterrupt:
        logger.info("Telegram-бот остановлен пользователем")
