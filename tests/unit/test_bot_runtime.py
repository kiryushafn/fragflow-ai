from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from fragflow.bot import BotConfigError, build_dispatcher, check_bot_config, create_bot
from fragflow.core.config import Settings

VALID_TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        _env_file=None,
        project_root=tmp_path,
        storage_dir=tmp_path / "storage",
        tmp_dir=tmp_path / "tmp",
        output_dir=tmp_path / "output",
        assets_dir=tmp_path / "assets",
    )
    base.update(overrides)
    return Settings(**base)


def test_bot_config_check_does_not_leak_token(tmp_path: Path) -> None:
    missing = check_bot_config(_settings(tmp_path, telegram_bot_token=None))
    assert missing["ok"] is False
    assert missing["token_configured"] is False
    assert missing["mode_supported"] is True

    configured = check_bot_config(
        _settings(tmp_path, telegram_bot_token=VALID_TOKEN, telegram_api_server="http://localhost:8081")
    )
    assert configured["ok"] is True
    assert configured["token_configured"] is True
    assert configured["api_server"] == "http://localhost:8081"
    dumped = json.dumps(configured, ensure_ascii=False)
    assert VALID_TOKEN not in dumped

    webhook = check_bot_config(_settings(tmp_path, telegram_bot_token=VALID_TOKEN, telegram_mode="webhook"))
    assert webhook["ok"] is False
    assert webhook["mode_supported"] is False


def test_create_bot_validates_configuration(tmp_path: Path) -> None:
    with pytest.raises(BotConfigError) as exc_info:
        create_bot(_settings(tmp_path, telegram_bot_token=None))
    assert "TELEGRAM_BOT_TOKEN" in str(exc_info.value)

    with pytest.raises(BotConfigError) as exc_info:
        create_bot(_settings(tmp_path, telegram_bot_token=VALID_TOKEN, telegram_mode="webhook"))
    assert "polling" in str(exc_info.value)

    with pytest.raises(BotConfigError) as exc_info:
        create_bot(
            _settings(
                tmp_path,
                telegram_bot_token=VALID_TOKEN,
                telegram_api_server="localhost:8081",
            )
        )
    assert "http" in str(exc_info.value)

    bot = create_bot(_settings(tmp_path, telegram_bot_token=VALID_TOKEN))
    try:
        assert bot.default.parse_mode == "HTML"
    finally:
        asyncio.run(bot.session.close())


def test_miniapp_config_check_and_menu_button(tmp_path: Path) -> None:
    from aiogram.types import MenuButtonCommands, MenuButtonWebApp

    from fragflow.bot.runtime import BOT_COMMANDS, configure_bot_ui
    from fragflow.miniapp.runner import (
        MiniAppConfigError,
        _validate_miniapp_settings,
        check_miniapp_config,
    )

    base = dict(telegram_bot_token=VALID_TOKEN)
    report = check_miniapp_config(_settings(tmp_path, **base))
    assert report["ok"] is True
    assert report["public_url"] is None
    assert report["local_url"] == "http://127.0.0.1:8088"
    assert VALID_TOKEN not in json.dumps(report, ensure_ascii=False)

    https = _settings(tmp_path, **base, miniapp_public_url="https://ff.example.trycloudflare.com")
    report_https = check_miniapp_config(https)
    assert report_https["ok"] and report_https["public_url_https"] is True
    _validate_miniapp_settings(https)

    http = _settings(tmp_path, **base, miniapp_public_url="http://ff.example.com")
    report_http = check_miniapp_config(http)
    assert report_http["ok"] is False and report_http["public_url_valid"] is False
    with pytest.raises(MiniAppConfigError):
        _validate_miniapp_settings(http)

    with pytest.raises(MiniAppConfigError):
        _validate_miniapp_settings(_settings(tmp_path, telegram_bot_token=None))
    with pytest.raises(MiniAppConfigError):
        _validate_miniapp_settings(_settings(tmp_path, **base, miniapp_port=0))

    assert any(command == "app" for command, _ in BOT_COMMANDS)

    class FakeUiBot:
        def __init__(self) -> None:
            self.commands: list | None = None
            self.menu_calls: list = []

        async def set_my_commands(self, commands):
            self.commands = commands

        async def set_chat_menu_button(self, menu_button):
            self.menu_calls.append(menu_button)

    async def scenario() -> None:
        bot = FakeUiBot()
        await configure_bot_ui(bot, https)
        assert bot.commands and any(c.command == "app" for c in bot.commands)
        assert len(bot.menu_calls) == 1
        assert isinstance(bot.menu_calls[0], MenuButtonWebApp)
        assert bot.menu_calls[0].web_app.url == "https://ff.example.trycloudflare.com"

        no_url = FakeUiBot()
        await configure_bot_ui(no_url, _settings(tmp_path, **base))
        assert len(no_url.menu_calls) == 1
        assert isinstance(no_url.menu_calls[0], MenuButtonCommands)

    asyncio.run(scenario())


def test_build_dispatcher_registers_router_and_dependencies(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    dp = build_dispatcher(settings)
    assert dp["settings"] is settings
    assert "job_storage" in dp.workflow_data
    assert "render_manager" in dp.workflow_data
    used = dp.resolve_used_update_types()
    assert "message" in used and "callback_query" in used
    assert len(dp.sub_routers) == 1
    # В роутере есть обработчики команд, callback-кнопок и загрузок.
    assert len(dp.sub_routers[0].message.handlers) >= 8
    assert len(dp.sub_routers[0].callback_query.handlers) >= 10
