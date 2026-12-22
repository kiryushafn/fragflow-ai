from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Sequence

from fragflow.core.exceptions import FFmpegError
from fragflow.core.logging import get_logger

logger = get_logger(__name__)


def _to_cmd(args: Sequence[str | Path]) -> list[str]:
    return [str(a) for a in args]


def run_command(cmd: Sequence[str | Path], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    """Запускает команду без shell. Возвращает CompletedProcess с текстовым выводом."""
    cmd_list = _to_cmd(cmd)
    logger.debug("Run command: %s", " ".join(cmd_list))
    try:
        proc = subprocess.run(
            cmd_list,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as e:
        raise FFmpegError(f"Команда не найдена: {cmd_list[0]}") from e
    except subprocess.TimeoutExpired as e:
        raise FFmpegError(f"Таймаут команды: {cmd_list[0]}") from e
    return proc


def run_ffmpeg(args: Sequence[str | Path], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    proc = run_command(["ffmpeg", *args], timeout=timeout)
    if proc.returncode != 0:
        # ffmpeg пишет детали в stderr
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-20:])
        raise FFmpegError(f"FFmpeg завершился с ошибкой ({proc.returncode}):\n{tail}")
    return proc


def run_command_bytes(cmd: Sequence[str | Path], timeout: int | None = None) -> subprocess.CompletedProcess[bytes]:
    """Запускает команду без shell и возвращает бинарный вывод (для аудио-потоков)."""
    cmd_list = _to_cmd(cmd)
    logger.debug("Run command (bytes): %s", " ".join(cmd_list))
    try:
        return subprocess.run(
            cmd_list,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as e:
        raise FFmpegError(f"Команда не найдена: {cmd_list[0]}") from e
    except subprocess.TimeoutExpired as e:
        raise FFmpegError(f"Таймаут команды: {cmd_list[0]}") from e


def run_ffprobe_json(input_path: str | Path, timeout: int | None = 60) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(input_path),
    ]
    proc = run_command(cmd, timeout=timeout)
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-20:])
        raise FFmpegError(f"FFprobe завершился с ошибкой ({proc.returncode}):\n{tail}")
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as e:
        raise FFmpegError(f"FFprobe вернул невалидный JSON: {e}") from e


def build_ffmpeg_cmd(args: Sequence[str | Path], overwrite: bool = True) -> list[str]:
    base: list[str] = ["ffmpeg", "-hide_banner"]
    if overwrite:
        base.append("-y")
    else:
        base.append("-n")
    base.extend(_to_cmd(args))
    return base
