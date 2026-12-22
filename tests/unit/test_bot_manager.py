from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from fragflow.bot.jobs import BotRenderManager
from fragflow.bot.storage import JobStorage
from fragflow.core.config import Settings
from fragflow.core.exceptions import RenderCancelled
from fragflow.engine.pipeline import MontageRequest


class FakeBot:
    def __init__(self, fail_video: bool = False) -> None:
        self.edits: list[dict] = []
        self.videos: list[dict] = []
        self.documents: list[dict] = []
        self.fail_video = fail_video

    async def edit_message_text(self, **kwargs):
        self.edits.append(kwargs)
        return True

    async def send_video(self, **kwargs):
        if self.fail_video:
            raise RuntimeError("video upload rejected")
        self.videos.append(kwargs)
        return True

    async def send_document(self, **kwargs):
        self.documents.append(kwargs)
        return True


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        _env_file=None,
        project_root=tmp_path,
        storage_dir=tmp_path / "storage",
        tmp_dir=tmp_path / "tmp",
        output_dir=tmp_path / "output",
        assets_dir=tmp_path / "assets",
        max_parallel_renders=1,
        telegram_max_send_mb=50,
    )
    base.update(overrides)
    return Settings(**base)


def _make_draft(storage: JobStorage, user_id: int = 1001, draft_id: str = "draft1") -> Path:
    draft = storage.draft_dir(user_id, draft_id)
    draft.mkdir(parents=True, exist_ok=True)
    (draft / "clip_001.mp4").write_bytes(b"fake-clip")
    return draft


def _request() -> MontageRequest:
    return MontageRequest(clips=[], game="cs2", style="clean", duration=6, width=1280, height=720, fps=30)


def _ok_pipeline(request, work_dir, progress_callback=None, cancel_event=None):
    assert all(Path(c).is_file() for c in request.clips)
    progress_callback(0.5, "Рендер видео")
    out = Path(work_dir) / "result.mp4"
    out.write_bytes(b"fake-mp4-data" * 100)
    progress_callback(1.0, "Готово")
    return {
        "ok": True,
        "output": str(out),
        "duration": 6.0,
        "size_bytes": out.stat().st_size,
        "width": request.width,
        "height": request.height,
        "fps": request.fps,
        "style": request.style,
        "game": request.game,
        "segments": 2,
        "warnings": ["тестовое предупреждение"],
        "artifacts_dir": str(Path(work_dir) / "artifacts"),
        "timeline": {},
        "report": {},
    }


def test_manager_runs_job_edits_progress_and_sends_video(tmp_path: Path) -> None:
    async def scenario() -> None:
        settings = _settings(tmp_path)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        bot = FakeBot()
        manager = BotRenderManager(settings, storage, pipeline_fn=_ok_pipeline)
        manager.bind_bot(bot)
        draft = _make_draft(storage)
        request = _request()

        job = await manager.submit(
            user_id=1001,
            chat_id=1001,
            status_message_id=55,
            draft_id="draft1",
            request=request,
            clip_files=["clip_001.mp4"],
        )
        assert job.job_id.startswith("j")
        assert manager.active_job(1001) is job
        finished = await manager.wait_job(job.job_id, timeout=10)
        assert finished.finalized and finished.status == "done"
        assert finished.progress == 1.0
        assert finished.output_path == str(Path(finished.output_path))
        assert Path(finished.output_path).is_file()
        assert manager.active_job(1001) is None
        assert not draft.exists()

        # Исходники перенесены в папку задачи, а не остались в черновике.
        assert request.clips and Path(request.clips[0]).parent == storage.job_dir(job.job_id) / "source"
        assert Path(request.clips[0]).is_file()

        edit_texts = [e["text"] for e in bot.edits]
        assert any("очередь" in t.lower() for t in edit_texts)
        assert any("Монтаж выполняется" in t for t in edit_texts)
        assert any("Монтаж завершён" in t for t in edit_texts)
        # Все обновления идут в исходное сообщение-статус.
        assert all(e["chat_id"] == 1001 and e["message_id"] == 55 for e in bot.edits)

        assert len(bot.videos) == 1
        video_call = bot.videos[0]
        assert video_call["chat_id"] == 1001
        assert video_call["duration"] == 6
        assert video_call["width"] == 1280 and video_call["height"] == 720
        assert "FRAGFLOW AI" in video_call["caption"]
        assert "тестовое предупреждение" in video_call["caption"]
        assert video_call["reply_markup"] is not None

        await manager.shutdown()

    asyncio.run(scenario())


def test_manager_rejects_second_active_job_and_cancels_running(tmp_path: Path) -> None:
    started = __import__("threading").Event()

    def blocking_pipeline(request, work_dir, progress_callback=None, cancel_event=None):
        out = Path(work_dir) / "result.mp4"
        out.write_bytes(b"partial")
        started.set()
        if cancel_event is not None and cancel_event.wait(timeout=5):
            raise RenderCancelled("Рендер отменён пользователем")
        raise AssertionError("Задача должна была быть отменена тестом")

    async def scenario() -> None:
        settings = _settings(tmp_path)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        bot = FakeBot()
        manager = BotRenderManager(settings, storage, pipeline_fn=blocking_pipeline)
        manager.bind_bot(bot)
        _make_draft(storage, 1001, "d1")
        _make_draft(storage, 2002, "d2")

        job1 = await manager.submit(
            user_id=1001,
            chat_id=1001,
            status_message_id=1,
            draft_id="d1",
            request=_request(),
            clip_files=["clip_001.mp4"],
        )
        for _ in range(200):
            if job1.status == "running":
                break
            await asyncio.sleep(0.01)
        assert job1.status == "running"

        with pytest.raises(Exception) as exc_info:
            await manager.submit(
                user_id=1001,
                chat_id=1001,
                status_message_id=2,
                draft_id="d1",
                request=_request(),
                clip_files=["clip_001.mp4"],
            )
        assert job1.job_id in str(exc_info.value)

        assert await manager.cancel_job(job1.job_id, 9999) == "not_found"
        assert await manager.cancel_job("j-unknown", 1001) == "not_found"
        assert await manager.cancel_job(job1.job_id, 1001) == "cancelling"
        finished = await manager.wait_job(job1.job_id, timeout=10)
        assert finished.status == "cancelled"
        assert manager.active_job(1001) is None
        assert not (finished.work_dir / "result.mp4").exists()
        assert not bot.videos
        assert "отменён" in bot.edits[-1]["text"].lower()
        assert await manager.cancel_job(job1.job_id, 1001) == "finished"

        await manager.shutdown()

    asyncio.run(scenario())


def test_manager_cancels_queued_job_and_handles_failures_and_fallback(tmp_path: Path) -> None:
    import threading

    release = threading.Event()
    started = threading.Event()

    def first_blocking(request, work_dir, progress_callback=None, cancel_event=None):
        started.set()
        release.wait(timeout=5)
        out = Path(work_dir) / "result.mp4"
        out.write_bytes(b"first")
        return {
            "ok": True,
            "output": str(out),
            "duration": 6.0,
            "size_bytes": out.stat().st_size,
            "width": 1280,
            "height": 720,
            "fps": 30,
            "style": request.style,
            "game": request.game,
            "segments": 1,
            "warnings": [],
            "artifacts_dir": str(Path(work_dir) / "artifacts"),
            "timeline": {},
            "report": {},
        }

    def failing_pipeline(request, work_dir, progress_callback=None, cancel_event=None):
        raise RuntimeError("тестовый сбой рендера")

    async def scenario() -> None:
        settings = _settings(tmp_path, max_parallel_renders=1)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        bot = FakeBot(fail_video=True)
        manager = BotRenderManager(settings, storage, pipeline_fn=first_blocking)
        manager.bind_bot(bot)
        _make_draft(storage, 1, "d1")
        _make_draft(storage, 2, "d2")

        job1 = await manager.submit(
            user_id=1, chat_id=1, status_message_id=11, draft_id="d1",
            request=_request(), clip_files=["clip_001.mp4"],
        )
        for _ in range(200):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()

        # Второй пользователь ждёт в очереди, пока единственный воркер занят.
        job2 = await manager.submit(
            user_id=2, chat_id=2, status_message_id=22, draft_id="d2",
            request=_request(), clip_files=["clip_001.mp4"],
        )
        assert job2.status == "queued"
        assert await manager.cancel_job(job2.job_id, 2) == "cancelled"
        assert job2.finalized and job2.status == "cancelled"
        assert manager.active_job(2) is None
        assert any("отменён" in e["text"].lower() and e["chat_id"] == 2 for e in bot.edits)

        release.set()
        done1 = await manager.wait_job(job1.job_id, timeout=10)
        assert done1.status == "done"
        # send_video упал — менеджер отправил документ как fallback.
        assert not bot.videos
        assert len(bot.documents) == 1
        assert bot.documents[0]["chat_id"] == 1

        # Проверка ошибки пайплайна: новая задача у того же пользователя.
        manager._pipeline = failing_pipeline
        _make_draft(storage, 1, "d3")
        job3 = await manager.submit(
            user_id=1, chat_id=1, status_message_id=33, draft_id="d3",
            request=_request(), clip_files=["clip_001.mp4"],
        )
        failed = await manager.wait_job(job3.job_id, timeout=10)
        assert failed.status == "failed"
        assert failed.error and "тестовый сбой рендера" in failed.error
        assert manager.active_job(1) is None
        assert any("Не удалось собрать ролик" in e["text"] for e in bot.edits if e["chat_id"] == 1)
        assert len(bot.documents) == 1  # для упавшей задачи ничего не отправлено

        await manager.shutdown()

    asyncio.run(scenario())
