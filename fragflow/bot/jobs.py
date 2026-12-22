from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from aiogram.types import FSInputFile

from fragflow.core.config import Settings
from fragflow.core.exceptions import FragflowError, RenderCancelled
from fragflow.core.logging import get_logger
from fragflow.engine.pipeline import MontageRequest, run_auto_montage

from . import keyboards, texts
from .storage import JobStorage

logger = get_logger(__name__)

PROGRESS_EDIT_INTERVAL = 2.0


class BotLike(Protocol):
    async def edit_message_text(self, **kwargs: Any) -> Any: ...

    async def send_video(self, **kwargs: Any) -> Any: ...

    async def send_document(self, **kwargs: Any) -> Any: ...


class ActiveJobError(FragflowError):
    """У пользователя уже есть активная задача монтажа."""

    def __init__(self, job_id: str) -> None:
        super().__init__(f"У вас уже есть активная задача {job_id}. Дождитесь завершения или отмените её.")
        self.job_id = job_id


@dataclass
class RenderJob:
    job_id: str
    user_id: int
    chat_id: int
    status_message_id: int | None
    request: MontageRequest
    work_dir: Path
    status: str = "queued"  # queued | running | done | failed | cancelled
    progress: float = 0.0
    stage: str = "В очереди"
    cancel_event: threading.Event = field(default_factory=threading.Event)
    finalized: bool = False
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    output_path: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    last_edit_at: float = 0.0
    progress_edit_in_flight: bool = False
    edit_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    send_to_chat: bool = True
    sent_to_chat: bool = False
    send_in_progress: bool = False


class BotRenderManager:
    """Очередь задач рендера для Telegram-бота.

    Тяжёлая работа (анализ, FFmpeg) выполняется в отдельных потоках через
    ``asyncio.to_thread``, чтобы event loop aiogram оставался отзывчивым.
    Количество одновременных рендеров ограничено ``settings.max_parallel_renders``.
    """

    def __init__(
        self,
        settings: Settings,
        storage: JobStorage,
        pipeline_fn: Callable[..., dict[str, Any]] = run_auto_montage,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self._pipeline = pipeline_fn
        self._bot: BotLike | None = None
        self._queue: asyncio.Queue[RenderJob | None] = asyncio.Queue()
        self._workers: list[asyncio.Task[Any]] = []
        self._jobs: dict[str, RenderJob] = {}
        self._user_active: dict[int, str] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ bot binding
    def bind_bot(self, bot: BotLike) -> None:
        self._bot = bot

    # ------------------------------------------------------------------ introspection
    def get_job(self, job_id: str) -> RenderJob | None:
        return self._jobs.get(job_id)

    def active_job(self, user_id: int) -> RenderJob | None:
        job_id = self._user_active.get(int(user_id))
        if not job_id:
            return None
        job = self._jobs.get(job_id)
        if job is None or job.finalized:
            return None
        return job

    def list_jobs(self, user_id: int, limit: int = 20) -> list[RenderJob]:
        uid = int(user_id)
        jobs = [job for job in self._jobs.values() if job.user_id == uid]
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return jobs[: max(1, int(limit))]

    # ------------------------------------------------------------------ lifecycle
    async def start(self, *args: Any, **kwargs: Any) -> None:
        if self._workers:
            return
        self.storage.ensure()
        workers = max(1, int(self.settings.max_parallel_renders))
        for i in range(workers):
            self._workers.append(asyncio.create_task(self._worker(i), name=f"fragflow-render-{i}"))

    async def shutdown(self, *args: Any, **kwargs: Any) -> None:
        if not self._workers:
            return
        for job in list(self._jobs.values()):
            if job.status in {"queued", "running"} and not job.finalized:
                job.cancel_event.set()
        for _ in self._workers:
            self._queue.put_nowait(None)
        try:
            await asyncio.wait_for(asyncio.gather(*self._workers, return_exceptions=True), timeout=15.0)
        except asyncio.TimeoutError:
            for worker in self._workers:
                worker.cancel()
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()

    # ------------------------------------------------------------------ submission / cancellation
    async def submit(
        self,
        *,
        user_id: int,
        chat_id: int,
        status_message_id: int | None,
        draft_id: str,
        request: MontageRequest,
        clip_files: list[str],
        music_file: str | None = None,
        send_to_chat: bool = True,
    ) -> RenderJob:
        existing = self.active_job(user_id)
        if existing is not None:
            raise ActiveJobError(existing.job_id)
        if self._bot is None:
            raise RuntimeError("Bot не привязан к менеджеру задач")
        await self.start()

        draft_dir = self.storage.draft_dir(user_id, draft_id)
        job_id = self.storage.new_job_id()
        clip_paths, music_path = self.storage.prepare_job_sources(
            job_id, draft_dir, clip_files, music_file
        )
        request.clips = [str(p) for p in clip_paths]
        request.music = str(music_path) if music_path is not None else None

        job = RenderJob(
            job_id=job_id,
            user_id=int(user_id),
            chat_id=int(chat_id),
            status_message_id=int(status_message_id) if status_message_id is not None else None,
            request=request,
            work_dir=self.storage.job_dir(job_id),
            send_to_chat=bool(send_to_chat),
        )
        self._jobs[job_id] = job
        self._user_active[int(user_id)] = job_id
        await self._edit_job(
            job,
            texts.queued_text(job_id),
            keyboards.cancel_job_keyboard(job_id),
            expected_status="queued",
        )
        self._queue.put_nowait(job)
        logger.info(
            "Задача %s поставлена в очередь: user=%s, clips=%s, duration=%s",
            job_id,
            user_id,
            len(request.clips),
            request.duration,
        )
        return job

    async def cancel_job(self, job_id: str, user_id: int) -> str:
        """Отменяет задачу. Возвращает not_found | finished | cancelled | cancelling."""
        job = self._jobs.get(job_id)
        if job is None or job.user_id != int(user_id):
            return "not_found"
        if job.finalized or job.status in {"done", "failed", "cancelled"}:
            return "finished"
        if job.status == "queued":
            job.cancel_event.set()
            job.status = "cancelled"
            job.finalized = True
            job.finished_at = time.time()
            job.stage = "Отменено"
            self._release_user(job)
            await self._edit_job(job, texts.cancelled_text(job_id), keyboards.after_result_keyboard())
            return "cancelled"
        if job.cancel_event.is_set():
            return "cancelling"
        job.cancel_event.set()
        logger.info("Запрошена отмена задачи %s", job_id)
        return "cancelling"

    async def cancel_user_jobs(self, user_id: int) -> tuple[RenderJob, str] | None:
        job = self.active_job(user_id)
        if job is None:
            return None
        status = await self.cancel_job(job.job_id, user_id)
        return job, status

    async def wait_job(self, job_id: str, timeout: float = 120.0) -> RenderJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        deadline = time.monotonic() + timeout
        while not job.finalized:
            if time.monotonic() > deadline:
                raise TimeoutError(f"Задача {job_id} не завершилась за {timeout:.1f} c")
            await asyncio.sleep(0.02)
        return job

    # ------------------------------------------------------------------ internals
    def _release_user(self, job: RenderJob) -> None:
        if self._user_active.get(job.user_id) == job.job_id:
            self._user_active.pop(job.user_id, None)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _edit_job(
        self,
        job: RenderJob,
        text: str,
        markup: Any = None,
        expected_status: str | None = None,
    ) -> None:
        if self._bot is None or job.status_message_id is None:
            return
        async with job.edit_lock:
            if expected_status is not None and job.status != expected_status:
                return
            try:
                await self._bot.edit_message_text(
                    chat_id=job.chat_id,
                    message_id=job.status_message_id,
                    text=text,
                    reply_markup=markup,
                )
            except Exception as exc:  # сообщение могло быть удалено/не изменено — задача важнее
                logger.warning("Не удалось обновить сообщение задачи %s: %s", job.job_id, exc)

    def _on_progress(self, job_id: str, fraction: float, stage: str) -> None:
        """Вызывается в event loop через call_soon_threadsafe из потока рендера."""
        job = self._jobs.get(job_id)
        if job is None or job.status != "running" or job.finalized:
            return
        job.progress = max(job.progress, max(0.0, min(1.0, float(fraction))))
        job.stage = stage
        if job.progress_edit_in_flight:
            return
        now = time.monotonic()
        if now - job.last_edit_at < PROGRESS_EDIT_INTERVAL and job.progress < 1.0:
            return
        job.last_edit_at = now
        job.progress_edit_in_flight = True
        self._spawn(self._flush_progress(job))

    async def _flush_progress(self, job: RenderJob) -> None:
        try:
            await self._edit_job(
                job,
                texts.progress_text(job.progress, job.stage, job.job_id),
                keyboards.cancel_job_keyboard(job.job_id),
                expected_status="running",
            )
        finally:
            job.progress_edit_in_flight = False

    async def _worker(self, index: int) -> None:
        loop = asyncio.get_running_loop()
        while True:
            job = await self._queue.get()
            if job is None:
                self._queue.task_done()
                break
            try:
                if job.finalized:
                    continue
                if job.cancel_event.is_set() or job.status == "cancelled":
                    await self._finalize_cancelled(job)
                    continue

                job.status = "running"
                job.started_at = time.time()
                job.stage = "Запуск"
                job.progress = max(job.progress, 0.01)
                logger.info("Задача %s запущена (worker %s)", job.job_id, index)
                await self._edit_job(
                    job,
                    texts.progress_text(job.progress, job.stage, job.job_id),
                    keyboards.cancel_job_keyboard(job.job_id),
                    expected_status="running",
                )

                def progress(fraction: float, stage: str) -> None:
                    loop.call_soon_threadsafe(self._on_progress, job.job_id, fraction, stage)

                try:
                    result = await asyncio.to_thread(
                        self._pipeline,
                        job.request,
                        job.work_dir,
                        progress_callback=progress,
                        cancel_event=job.cancel_event,
                    )
                except RenderCancelled:
                    await self._finalize_cancelled(job)
                except Exception as exc:
                    logger.exception("Ошибка монтажа в задаче %s", job.job_id)
                    await self._finalize_failed(job, exc)
                else:
                    if job.cancel_event.is_set() or job.status == "cancelled":
                        await self._finalize_cancelled(job, delete_output=True)
                    else:
                        await self._finalize_done(job, result)
            except asyncio.CancelledError:
                job.cancel_event.set()
                raise
            except Exception as exc:
                logger.exception("Непредвиденная ошибка обработчика задачи %s", job.job_id)
                if not job.finalized:
                    await self._finalize_failed(job, exc)
            finally:
                self._release_user(job)
                self._queue.task_done()

    async def _finalize_done(self, job: RenderJob, result: dict[str, Any]) -> None:
        if job.finalized:
            return
        # Флаг выставляется до status="done", чтобы Mini App не решил, что
        # автоотправка в чат уже не состоится, в момент между рендером и отправкой.
        job.send_in_progress = bool(job.send_to_chat)
        job.status = "done"
        job.finalized = True
        job.finished_at = time.time()
        job.progress = 1.0
        job.stage = "Готово"
        job.result = result
        job.output_path = str(result.get("output") or "")
        logger.info("Задача %s завершена: %s", job.job_id, job.output_path)
        await self._edit_job(
            job,
            texts.done_status_text(job.job_id, result),
            keyboards.after_result_keyboard(),
            expected_status="done",
        )
        if job.send_to_chat:
            try:
                await self._send_result(job, result)
            finally:
                job.send_in_progress = False
        else:
            job.send_in_progress = False

    async def send_result_to_chat(self, job_id: str, user_id: int) -> bool:
        """Повторно (или по запросу Mini App) отправляет готовый ролик в чат пользователя."""
        job = self._jobs.get(str(job_id))
        if job is None or job.user_id != int(user_id):
            return False
        if job.status != "done" or not job.result:
            return False
        return await self._send_result(job, job.result, force=True)

    async def _finalize_failed(self, job: RenderJob, exc: BaseException) -> None:
        if job.finalized:
            return
        job.status = "failed"
        job.finalized = True
        job.finished_at = time.time()
        job.stage = "Ошибка"
        job.error = str(exc) or exc.__class__.__name__
        logger.error("Задача %s завершилась ошибкой: %s", job.job_id, job.error)
        await self._edit_job(
            job,
            texts.failed_text(job.job_id, job.error),
            keyboards.after_result_keyboard(),
            expected_status="failed",
        )

    async def _finalize_cancelled(self, job: RenderJob, delete_output: bool = False) -> None:
        if job.finalized:
            return
        job.status = "cancelled"
        job.finalized = True
        job.finished_at = time.time()
        job.stage = "Отменено"
        if delete_output or (job.work_dir / "result.mp4").exists():
            try:
                (job.work_dir / "result.mp4").unlink(missing_ok=True)
            except OSError:
                logger.warning("Не удалось удалить отменённый результат задачи %s", job.job_id)
        logger.info("Задача %s отменена", job.job_id)
        await self._edit_job(
            job,
            texts.cancelled_text(job.job_id),
            keyboards.after_result_keyboard(),
            expected_status="cancelled",
        )

    async def _send_result(
        self,
        job: RenderJob,
        result: dict[str, Any],
        *,
        force: bool = False,
    ) -> bool:
        if self._bot is None:
            return False
        if job.sent_to_chat and not force:
            return True
        if not job.send_to_chat and not force:
            return False
        output = Path(str(result.get("output") or job.output_path or ""))
        if not output.is_file() or output.stat().st_size == 0:
            await self._edit_job(
                job,
                texts.failed_text(job.job_id, "Файл результата не найден после рендера"),
                keyboards.after_result_keyboard(),
            )
            return False

        size_bytes = output.stat().st_size
        size_mb = size_bytes / (1024 * 1024)
        limit_mb = int(self.settings.telegram_max_send_mb)
        if size_bytes > limit_mb * 1024 * 1024:
            await self._edit_job(
                job,
                texts.result_too_large_text(job.job_id, size_mb, limit_mb),
                keyboards.after_result_keyboard(),
            )
            return False

        caption = texts.result_caption(job.job_id, result)
        markup = keyboards.after_result_keyboard()
        filename = f"fragflow_{job.job_id}.mp4"
        try:
            await self._bot.send_video(
                chat_id=job.chat_id,
                video=FSInputFile(output, filename=filename),
                caption=caption,
                duration=max(1, int(round(float(result.get("duration") or 1.0)))),
                width=int(result.get("width") or 0) or None,
                height=int(result.get("height") or 0) or None,
                supports_streaming=True,
                reply_markup=markup,
            )
            job.sent_to_chat = True
            return True
        except Exception as exc:
            logger.warning("send_video не удался для задачи %s (%s), пробуем send_document", job.job_id, exc)
        try:
            await self._bot.send_document(
                chat_id=job.chat_id,
                document=FSInputFile(output, filename=filename),
                caption=caption,
                reply_markup=markup,
            )
            job.sent_to_chat = True
            return True
        except Exception as exc:
            logger.exception("Не удалось отправить результат задачи %s", job.job_id)
            await self._edit_job(
                job,
                texts.result_send_failed_text(job.job_id, str(exc)),
                keyboards.after_result_keyboard(),
            )
            return False
