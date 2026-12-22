from __future__ import annotations

from typing import Literal

from fragflow.core.logging import get_logger
from fragflow.engine.media.ffmpeg import run_command

logger = get_logger(__name__)

EncoderMode = Literal["auto", "on", "off"]


def has_nvenc() -> bool:
    proc = run_command(["ffmpeg", "-hide_banner", "-encoders"])
    if proc.returncode != 0:
        return False
    return "h264_nvenc" in (proc.stdout or "")


def choose_video_encoder(use_nvenc: EncoderMode = "auto", crf: int = 23) -> list[str]:
    want_nvenc = use_nvenc == "on" or (use_nvenc == "auto" and has_nvenc())
    if use_nvenc == "on" and not has_nvenc():
        logger.warning("NVENC запрошен, но не найден. Используется libx264.")
        want_nvenc = False
    if want_nvenc:
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", str(crf)]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf)]
