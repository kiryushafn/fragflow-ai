from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from fragflow.core.exceptions import MediaError
from .probe import MediaInfo, probe_media

SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


@dataclass(slots=True)
class ClipSource:
    path: Path
    info: MediaInfo

    @property
    def duration(self) -> float:
        return float(self.info.duration or 0.0)


def discover_video_inputs(input_path: str | Path) -> list[Path]:
    """Принимает файл или директорию и возвращает список видеофайлов."""
    p = Path(input_path)
    if not p.exists():
        raise MediaError(f"Путь не найден: {p}")
    if p.is_file():
        return [p]
    files = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED_VIDEO_EXTENSIONS]
    # Естественная сортировка по имени
    files.sort(key=lambda x: x.name.lower())
    return files


def load_clips(paths: Iterable[str | Path], max_clips: int = 30) -> list[ClipSource]:
    clip_paths = [Path(p) for p in paths]
    if not clip_paths:
        raise MediaError("Не найдено ни одного видеофайла")
    if len(clip_paths) > max_clips:
        raise MediaError(f"Слишком много клипов: {len(clip_paths)} (лимит {max_clips})")

    clips: list[ClipSource] = []
    for p in clip_paths:
        info = probe_media(p)
        if not info.has_video:
            raise MediaError(f"В файле нет видеопотока: {p}")
        if (info.duration or 0) <= 0:
            raise MediaError(f"Не удалось определить длительность или файл пустой: {p}")
        clips.append(ClipSource(path=p.resolve(), info=info))
    return clips
