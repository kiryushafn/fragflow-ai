from __future__ import annotations

from fragflow.engine.games.registry import SUPPORTED_GAMES
from fragflow.engine.media.ingest import SUPPORTED_VIDEO_EXTENSIONS

GAME_LABELS: dict[str, str] = dict(SUPPORTED_GAMES)
STYLE_LABELS: dict[str, str] = {
    "clean": "Clean",
    "aggressive": "Aggressive",
    "smooth": "Smooth",
}
# code -> (подпись, ширина, высота)
FORMAT_OPTIONS: dict[str, tuple[str, int, int]] = {
    "16:9": ("16:9 горизонтальный", 1280, 720),
    "9:16": ("9:16 вертикальный", 720, 1280),
    "1:1": ("1:1 квадрат", 1080, 1080),
    "4:5": ("4:5 портрет", 1080, 1350),
}
DURATION_OPTIONS: tuple[int, ...] = (15, 30, 45, 60, 90)
DEFAULT_FPS: int = 30
DEFAULT_SEED: int = 42
AUDIO_EXTENSIONS: set[str] = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".opus", ".wma"}
VIDEO_EXTENSIONS: set[str] = set(SUPPORTED_VIDEO_EXTENSIONS)
MIME_EXTENSIONS: dict[str, str] = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/webm": ".webm",
    "video/x-msvideo": ".avi",
    "video/x-m4v": ".m4v",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
}


def format_resolution(fmt: str) -> tuple[int, int]:
    label = FORMAT_OPTIONS.get(fmt, FORMAT_OPTIONS["16:9"])
    return label[1], label[2]
