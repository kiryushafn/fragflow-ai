from __future__ import annotations

from pathlib import Path

import numpy as np

from fragflow.core.exceptions import FFmpegError, MediaError
from .ffmpeg import run_command_bytes


def decode_audio_mono(path: str | Path, sample_rate: int = 22050) -> np.ndarray:
    """Декодирует аудиодорожку в mono float32 через FFmpeg (без временных файлов).

    Возвращает пустой массив, если аудиодорожки нет.
    """
    p = Path(path)
    if not p.exists():
        raise MediaError(f"Файл не найден: {p}")

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(p),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "-",
    ]
    proc = run_command_bytes(cmd, timeout=120)
    if proc.returncode != 0:
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace")
        # Нет аудиопотока — это не всегда ошибка для клипа без звука
        if "does not contain any stream" in stderr or "Output file #0 does not contain" in stderr:
            return np.zeros(0, dtype=np.float32)
        raise FFmpegError(f"Не удалось декодировать аудио: {stderr.strip()[-500:]}")

    raw = proc.stdout or b""
    if not raw:
        return np.zeros(0, dtype=np.float32)
    # f32le: 4 байта на сэмпл
    usable = len(raw) - (len(raw) % 4)
    return np.frombuffer(raw[:usable], dtype="<f4").astype(np.float32, copy=False)


def audio_duration(audio: np.ndarray, sample_rate: int) -> float:
    return float(audio.shape[0]) / float(sample_rate) if sample_rate > 0 else 0.0
