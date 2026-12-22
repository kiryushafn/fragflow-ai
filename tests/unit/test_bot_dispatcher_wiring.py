from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, MessageEntity, Update, User

from fragflow.bot import build_dispatcher, texts
from fragflow.bot.states import FlowStates
from fragflow.core.config import Settings

VALID_TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


class FakeSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[object] = []

    async def close(self) -> None:
        return None

    async def make_request(self, bot, method, timeout=None):
        self.requests.append(method)
        if isinstance(method, SendMessage):
            return Message(
                message_id=100 + len(self.requests),
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
                reply_markup=method.reply_markup,
            )
        if isinstance(method, EditMessageText):
            return Message(
                message_id=method.message_id or 1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id or 1, type="private"),
                text=method.text,
                reply_markup=method.reply_markup,
            )
        if isinstance(method, AnswerCallbackQuery):
            return True
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        if False:  # pragma: no cover - требуется только для сигнатуры абстрактного метода
            yield b""


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        project_root=tmp_path,
        storage_dir=tmp_path / "storage",
        tmp_dir=tmp_path / "tmp",
        output_dir=tmp_path / "output",
        assets_dir=tmp_path / "assets",
        telegram_bot_token=VALID_TOKEN,
    )


def test_dispatcher_injects_dependencies_for_commands_and_callbacks(tmp_path: Path) -> None:
    async def scenario() -> None:
        settings = _settings(tmp_path)
        session = FakeSession()
        bot = Bot(
            token=VALID_TOKEN,
            session=session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        dp = build_dispatcher(settings)
        manager = dp["render_manager"]
        manager.bind_bot(bot)
        await manager.start()

        user = User(id=1001, is_bot=False, first_name="Tester")
        chat = Chat(id=1001, type="private")
        command_message = Message(
            message_id=10,
            date=datetime.now(timezone.utc),
            chat=chat,
            from_user=user,
            text="/start",
            entities=[MessageEntity(type="bot_command", offset=0, length=6)],
        )
        await dp.feed_update(bot, Update(update_id=1, message=command_message))
        send_requests = [r for r in session.requests if isinstance(r, SendMessage)]
        assert len(send_requests) == 1
        assert send_requests[0].text == texts.MAIN_MENU_TEXT
        assert send_requests[0].reply_markup is not None

        # Нажатие «Создать ролик»: callback должен пройти через router, FSM и edit_text.
        menu_message = Message(
            message_id=11,
            date=datetime.now(timezone.utc),
            chat=chat,
            from_user=user,
            text=texts.MAIN_MENU_TEXT,
        )
        callback = CallbackQuery(
            id="cb-1",
            from_user=user,
            chat_instance="test-chat-instance",
            data="menu:create",
            message=menu_message,
        )
        await dp.feed_update(bot, Update(update_id=2, callback_query=callback))
        edit_requests = [r for r in session.requests if isinstance(r, EditMessageText)]
        assert len(edit_requests) == 1
        assert edit_requests[0].text == texts.GAME_PROMPT
        assert edit_requests[0].reply_markup is not None
        assert any(isinstance(r, AnswerCallbackQuery) for r in session.requests)

        state = dp.fsm.get_context(bot=bot, chat_id=1001, user_id=1001)
        assert await state.get_state() == FlowStates.game.state
        data = await state.get_data()
        assert data.get("draft_id")

        # /help и /status также должны получать зависимости из Dispatcher.
        help_message = Message(
            message_id=12,
            date=datetime.now(timezone.utc),
            chat=chat,
            from_user=user,
            text="/status",
            entities=[MessageEntity(type="bot_command", offset=0, length=7)],
        )
        await dp.feed_update(bot, Update(update_id=3, message=help_message))
        status_requests = [r for r in session.requests if isinstance(r, SendMessage)]
        assert "Активных задач монтажа нет" in status_requests[-1].text

        await manager.shutdown()
        await bot.session.close()

    asyncio.run(scenario())
