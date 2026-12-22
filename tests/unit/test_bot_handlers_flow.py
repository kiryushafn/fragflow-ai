from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from types import SimpleNamespace

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from fragflow.bot import handlers
from fragflow.bot.jobs import BotRenderManager
from fragflow.bot.states import FlowStates
from fragflow.bot.storage import JobStorage
from fragflow.core.config import Settings


class FakeUser:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


class FakeChat:
    def __init__(self, chat_id: int) -> None:
        self.id = chat_id


class FakeMessage:
    def __init__(self, user_id: int = 1001, chat_id: int = 1001, message_id: int = 500) -> None:
        self.from_user = FakeUser(user_id)
        self.chat = FakeChat(chat_id)
        self.message_id = message_id
        self.bot = None
        self.video = None
        self.animation = None
        self.document = None
        self.audio = None
        self.answers: list[tuple[str, object]] = []
        self.edits: list[tuple[str, object]] = []

    async def answer(self, text: str, reply_markup=None, **kwargs):
        self.answers.append((text, reply_markup))
        return None

    async def edit_text(self, text: str, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return None


class FakeCallback:
    def __init__(self, data: str, message: FakeMessage, bot, user_id: int = 1001) -> None:
        self.data = data
        self.message = message
        self.from_user = FakeUser(user_id)
        self.bot = bot
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text: str | None = None, show_alert: bool = False, **kwargs):
        self.answers.append((text, show_alert))
        return None


class FakeBot:
    def __init__(self) -> None:
        self.sources: dict[str, Path] = {}
        self.messages: list[dict] = []
        self.edits: list[dict] = []
        self.videos: list[dict] = []
        self.documents: list[dict] = []
        self.actions: list[tuple] = []

    async def send_message(self, chat_id: int, text: str, reply_markup=None, **kwargs):
        self.messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return None

    async def edit_message_text(self, **kwargs):
        self.edits.append(kwargs)
        return True

    async def send_chat_action(self, chat_id: int, action):
        self.actions.append((chat_id, action))
        return True

    async def download(self, file_id: str, destination: Path, **kwargs):
        src = self.sources[file_id]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, destination)
        return destination

    async def send_video(self, **kwargs):
        self.videos.append(kwargs)
        return True

    async def send_document(self, **kwargs):
        self.documents.append(kwargs)
        return True


def test_full_wizard_flow_uploads_job_start_and_cancel(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    clip_src = root / "assets" / "test_media" / "clips" / "clip_01.mp4"
    music_src = root / "assets" / "test_media" / "music" / "test_track.wav"

    settings = Settings(
        _env_file=None,
        project_root=tmp_path,
        storage_dir=tmp_path / "storage",
        tmp_dir=tmp_path / "tmp",
        output_dir=tmp_path / "output",
        assets_dir=tmp_path / "assets",
        max_parallel_renders=1,
        telegram_max_upload_mb=20,
        telegram_max_send_mb=50,
    )
    storage = JobStorage(settings.storage_path)
    storage.ensure()
    captured: dict = {}

    def fake_pipeline(request, work_dir, progress_callback=None, cancel_event=None):
        captured["request"] = request
        captured["work_dir"] = Path(work_dir)
        assert all(Path(c).is_file() for c in request.clips)
        assert request.music and Path(request.music).is_file()
        progress_callback(0.6, "Рендер видео")
        out = Path(work_dir) / "result.mp4"
        out.write_bytes(b"fake-mp4" * 200)
        progress_callback(1.0, "Готово")
        return {
            "ok": True,
            "output": str(out),
            "duration": 15.0,
            "size_bytes": out.stat().st_size,
            "width": request.width,
            "height": request.height,
            "fps": request.fps,
            "style": request.style,
            "game": request.game,
            "segments": 4,
            "warnings": [],
            "artifacts_dir": str(Path(work_dir) / "artifacts"),
            "timeline": {},
            "report": {},
        }

    async def scenario() -> None:
        bot = FakeBot()
        bot.sources = {"clip-file": clip_src, "music-file": music_src}
        manager = BotRenderManager(settings, storage, pipeline_fn=fake_pipeline)
        manager.bind_bot(bot)

        fsm_storage = MemoryStorage()
        state = FSMContext(
            storage=fsm_storage,
            key=StorageKey(bot_id=1, chat_id=1001, user_id=1001),
        )
        ui_message = FakeMessage()

        def callback(data: str) -> FakeCallback:
            return FakeCallback(data, ui_message, bot)

        # Шаг 0: меню -> мастер.
        cb = callback("menu:create")
        await handlers.cb_menu_create(cb, state, storage)
        assert await state.get_state() == FlowStates.game.state
        assert cb.answers == [(None, False)]
        assert bot.messages[-1]["reply_markup"] is not None

        # Шаги 1-4: игра, стиль, длительность, формат.
        await handlers.cb_flow_game(callback("flow:game:cs2"), state)
        assert await state.get_state() == FlowStates.style.state
        await handlers.cb_flow_style(callback("flow:style:clean"), state)
        assert await state.get_state() == FlowStates.duration.state
        await handlers.cb_flow_duration(callback("flow:duration:15"), state)
        assert await state.get_state() == FlowStates.format.state
        await handlers.cb_flow_format(callback("flow:format:16:9"), state, settings)
        assert await state.get_state() == FlowStates.clips.state
        data = await state.get_data()
        assert data["game"] == "cs2" and data["style"] == "clean"
        assert data["duration"] == 15 and data["format"] == "16:9"

        # Шаг 5: загрузка реального синтетического клипа через fake download.
        upload_msg = FakeMessage()
        upload_msg.video = SimpleNamespace(
            file_id="clip-file",
            file_name="Мой клип.mp4",
            file_size=clip_src.stat().st_size,
            mime_type="video/mp4",
        )
        await handlers.msg_clip_upload(upload_msg, state, settings, storage, bot)
        data = await state.get_data()
        assert len(data["clips"]) == 1
        assert data["clips"][0]["file"] == "clip_001.mp4"
        assert 5.5 <= data["clips"][0]["duration"] <= 6.5
        draft_dir = storage.draft_dir(1001, data["draft_id"])
        assert (draft_dir / "clip_001.mp4").is_file()
        assert "Загруженные клипы" in upload_msg.answers[-1][0]

        # Не-видео документ отклоняется, состояние не меняется.
        bad_msg = FakeMessage()
        bad_msg.document = SimpleNamespace(
            file_id="x", file_name="notes.txt", file_size=10, mime_type="text/plain"
        )
        await handlers.msg_clip_upload(bad_msg, state, settings, storage, bot)
        assert "не видеофайл" in bad_msg.answers[-1][0].lower()
        assert len((await state.get_data())["clips"]) == 1

        # Переход к музыке.
        done_cb = callback("clips:done")
        await handlers.cb_clips_done(done_cb, state)
        assert await state.get_state() == FlowStates.music.state

        # Шаг 6: загрузка реальной синтетической музыки.
        music_msg = FakeMessage()
        music_msg.audio = SimpleNamespace(
            file_id="music-file",
            file_name="track.wav",
            file_size=music_src.stat().st_size,
            mime_type="audio/wav",
        )
        await handlers.msg_music_upload(music_msg, state, settings, storage, bot)
        data = await state.get_data()
        assert data["music"]["file"] == "music.wav"
        assert 19.0 <= data["music"]["duration"] <= 21.0
        assert await state.get_state() == FlowStates.confirm.state
        confirm_text, confirm_markup = music_msg.answers[-1]
        assert "Проверьте параметры монтажа" in confirm_text
        assert "track.wav" in confirm_text and "16:9" in confirm_text
        assert confirm_markup is not None

        # Запуск задачи.
        start_cb = callback("job:start")
        await handlers.cb_job_start(start_cb, state, settings, storage, manager)
        assert await state.get_state() is None
        assert start_cb.answers and "Монтаж запущен" in (start_cb.answers[-1][0] or "")
        assert len(manager._jobs) == 1
        job = next(iter(manager._jobs.values()))
        finished = await manager.wait_job(job.job_id, timeout=10)
        assert finished.status == "done"

        request = captured["request"]
        assert request.game == "cs2" and request.style == "clean"
        assert request.duration == 15 and request.width == 1280 and request.height == 720
        assert request.fps == 30 and request.format == "16:9"
        assert len(request.clips) == 1 and Path(request.clips[0]).name == "clip_001.mp4"
        assert Path(request.clips[0]).parent == storage.job_dir(job.job_id) / "source"
        assert request.music and Path(request.music).name == "music.wav"
        assert not draft_dir.exists()
        assert len(bot.videos) == 1
        assert "FRAGFLOW AI" in bot.videos[0]["caption"]

        # Повторная отмена завершённой задачи даёт предупреждение.
        cancel_cb = callback(f"job:cancel:{job.job_id}")
        await handlers.cb_job_cancel(cancel_cb, manager)
        assert cancel_cb.answers[-1] == ("Задача уже завершена.", True)

        # /status и /cancel без активных задач.
        status_msg = FakeMessage()
        await handlers.cmd_status(status_msg, manager)
        assert "Активных задач монтажа нет" in status_msg.answers[-1][0]
        cancel_msg = FakeMessage()
        await handlers.cmd_cancel(cancel_msg, state, storage, manager)
        assert "Нечего отменять" in cancel_msg.answers[-1][0]

        # Новый мастер и отмена черновика очищают файлы.
        await handlers.cb_menu_create(callback("menu:create"), state, storage)
        new_data = await state.get_data()
        new_draft = storage.draft_dir(1001, new_data["draft_id"])
        new_draft.mkdir(parents=True, exist_ok=True)
        (new_draft / "clip_001.mp4").write_bytes(b"x")
        flow_cancel = callback("flow:cancel")
        await handlers.cb_flow_cancel(flow_cancel, state, storage)
        assert await state.get_state() is None
        assert not new_draft.exists()
        assert "отменено" in bot.messages[-1]["text"].lower()

        await manager.shutdown()

    asyncio.run(scenario())


class SlowDownloadBot(FakeBot):
    """FakeBot с задержкой скачивания: воспроизводит параллельные update-ы Telegram."""

    async def download(self, file_id: str, destination: Path, **kwargs):
        await asyncio.sleep(0.15)
        return await super().download(file_id, destination, **kwargs)


def test_parallel_clip_uploads_are_serialized_per_user(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    clip_src = root / "assets" / "test_media" / "clips" / "clip_01.mp4"

    settings = Settings(
        _env_file=None,
        project_root=tmp_path,
        storage_dir=tmp_path / "storage",
        tmp_dir=tmp_path / "tmp",
        output_dir=tmp_path / "output",
        assets_dir=tmp_path / "assets",
        telegram_max_upload_mb=20,
        telegram_max_send_mb=50,
    )
    storage = JobStorage(settings.storage_path)
    storage.ensure()

    async def scenario() -> None:
        bot = SlowDownloadBot()
        bot.sources = {"clip-a": clip_src, "clip-b": clip_src, "clip-c": clip_src}

        fsm_storage = MemoryStorage()
        state = FSMContext(
            storage=fsm_storage,
            key=StorageKey(bot_id=1, chat_id=2002, user_id=2002),
        )
        ui_message = FakeMessage(user_id=2002, chat_id=2002)

        def callback(data: str) -> FakeCallback:
            return FakeCallback(data, ui_message, bot, user_id=2002)

        await handlers.cb_menu_create(callback("menu:create"), state, storage)
        await handlers.cb_flow_game(callback("flow:game:cs2"), state)
        await handlers.cb_flow_style(callback("flow:style:clean"), state)
        await handlers.cb_flow_duration(callback("flow:duration:15"), state)
        await handlers.cb_flow_format(callback("flow:format:16:9"), state, settings)
        assert await state.get_state() == FlowStates.clips.state

        messages = []
        for file_id, name in (("clip-a", "a.mp4"), ("clip-b", "b.mp4"), ("clip-c", "c.mp4")):
            msg = FakeMessage(user_id=2002, chat_id=2002)
            msg.video = SimpleNamespace(
                file_id=file_id,
                file_name=name,
                file_size=clip_src.stat().st_size,
                mime_type="video/mp4",
            )
            messages.append(msg)

        # Три update-а приходят почти одновременно — как при отправке альбома видео.
        await asyncio.gather(
            *(handlers.msg_clip_upload(m, state, settings, storage, bot) for m in messages)
        )

        data = await state.get_data()
        clips = data["clips"]
        assert sorted(c["file"] for c in clips) == ["clip_001.mp4", "clip_002.mp4", "clip_003.mp4"]
        assert sorted(c["name"] for c in clips) == ["a.mp4", "b.mp4", "c.mp4"]
        draft_dir = storage.draft_dir(2002, data["draft_id"])
        for clip in clips:
            assert (draft_dir / clip["file"]).is_file()
        texts = [m.answers[-1][0] for m in messages]
        assert any("Клипов: 3/30" in t for t in texts), texts

    asyncio.run(scenario())
