from __future__ import annotations

import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fragflow.core.exceptions import MediaError

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _safe_component(value: str, fallback: str = "item") -> str:
    cleaned = _SAFE_ID_RE.sub("", str(value))[:48]
    return cleaned or fallback


class JobStorage:
    """Файловое хранилище черновиков и задач бота.

    Структура:
      <storage_root>/drafts/<user_id>/<draft_id>/clip_001.mp4
      <storage_root>/jobs/<job_id>/source/...
      <storage_root>/jobs/<job_id>/artifacts/...
      <storage_root>/jobs/<job_id>/result.mp4
    """

    def __init__(self, storage_root: str | Path) -> None:
        self.root = Path(storage_root)
        self.drafts_dir = self.root / "drafts"
        self.jobs_dir = self.root / "jobs"

    def ensure(self) -> None:
        self.drafts_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def new_draft_id() -> str:
        return secrets.token_hex(8)

    @staticmethod
    def new_job_id() -> str:
        stamp = datetime.now(timezone.utc).strftime("%y%m%d%H%M%S")
        return f"j{stamp}{secrets.token_hex(2)}"

    def draft_dir(self, user_id: int, draft_id: str) -> Path:
        return self.drafts_dir / str(int(user_id)) / _safe_component(draft_id, "draft")

    def job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / _safe_component(job_id, "job")

    def create_job(self, job_id: str) -> Path:
        job_dir = self.job_dir(job_id)
        (job_dir / "source").mkdir(parents=True, exist_ok=True)
        (job_dir / "artifacts").mkdir(parents=True, exist_ok=True)
        return job_dir

    def remove_job_dir(self, job_id: str) -> None:
        shutil.rmtree(self.job_dir(job_id), ignore_errors=True)

    def cleanup_draft(self, user_id: int, draft_id: str) -> None:
        path = self.draft_dir(user_id, draft_id)
        shutil.rmtree(path, ignore_errors=True)
        parent = path.parent
        try:
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass

    def prepare_job_sources(
        self,
        job_id: str,
        draft_dir: Path,
        clip_files: list[str],
        music_file: str | None = None,
    ) -> tuple[list[Path], Path | None]:
        """Переносит исходники из черновика в папку задачи.

        Все файлы проверяются до переноса, чтобы не оставить задачу с частью исходников.
        """
        if not clip_files:
            raise MediaError("В черновике нет клипов")
        draft_root = draft_dir.resolve()

        def _resolve(name: str) -> Path:
            candidate = (draft_root / name).resolve()
            if candidate != draft_root and draft_root not in candidate.parents:
                raise MediaError("Некорректный путь к загруженному файлу")
            if not candidate.is_file():
                raise MediaError(f"Загруженный файл не найден: {name}")
            return candidate

        sources = [(name, _resolve(name)) for name in clip_files]
        music_source: tuple[str, Path] | None = None
        if music_file:
            music_source = (music_file, _resolve(music_file))

        job_dir = self.create_job(job_id)
        source_dir = job_dir / "source"
        clip_paths: list[Path] = []
        try:
            for name, src in sources:
                dest = source_dir / Path(name).name
                shutil.move(str(src), str(dest))
                clip_paths.append(dest)
            music_path: Path | None = None
            if music_source is not None:
                name, src = music_source
                dest = source_dir / Path(name).name
                shutil.move(str(src), str(dest))
                music_path = dest
        except Exception:
            self.remove_job_dir(job_id)
            raise

        shutil.rmtree(draft_root, ignore_errors=True)
        try:
            parent = draft_root.parent
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass
        return clip_paths, music_path
