from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from fragflow.core.exceptions import MediaError
from .ffmpeg import run_ffprobe_json


def _parse_rate(value: str | None) -> float | None:
    if not value or value in {"0/0", "N/A"}:
        return None
    try:
        if "/" in value:
            frac = Fraction(value)
            if frac.denominator == 0:
                return None
            return float(frac)
        return float(value)
    except Exception:
        return None


@dataclass(slots=True)
class StreamInfo:
    index: int
    codec_type: str
    codec_name: str | None = None
    width: int | None = None
    height: int | None = None
    pix_fmt: str | None = None
    avg_frame_rate: float | None = None
    r_frame_rate: float | None = None
    nb_frames: int | None = None
    duration: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bit_rate: int | None = None
    tags: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class MediaInfo:
    path: Path
    format_name: str | None
    duration: float | None
    size_bytes: int | None
    bit_rate: int | None
    streams: list[StreamInfo]

    @property
    def video(self) -> StreamInfo | None:
        for s in self.streams:
            if s.codec_type == "video" and (s.codec_name or "").lower() not in {"mjpeg", "png"}:
                return s
        for s in self.streams:
            if s.codec_type == "video":
                return s
        return None

    @property
    def audio(self) -> StreamInfo | None:
        for s in self.streams:
            if s.codec_type == "audio":
                return s
        return None

    @property
    def has_video(self) -> bool:
        return self.video is not None

    @property
    def has_audio(self) -> bool:
        return self.audio is not None

    @property
    def width(self) -> int | None:
        return self.video.width if self.video else None

    @property
    def height(self) -> int | None:
        return self.video.height if self.video else None

    @property
    def fps(self) -> float | None:
        v = self.video
        if not v:
            return None
        return v.avg_frame_rate or v.r_frame_rate

    def summary(self) -> dict[str, Any]:
        v = self.video
        a = self.audio
        return {
            "path": str(self.path),
            "format": self.format_name,
            "duration": self.duration,
            "size_bytes": self.size_bytes,
            "bit_rate": self.bit_rate,
            "has_video": self.has_video,
            "has_audio": self.has_audio,
            "video": None
            if not v
            else {
                "codec": v.codec_name,
                "width": v.width,
                "height": v.height,
                "fps": v.avg_frame_rate or v.r_frame_rate,
                "pix_fmt": v.pix_fmt,
            },
            "audio": None
            if not a
            else {
                "codec": a.codec_name,
                "sample_rate": a.sample_rate,
                "channels": a.channels,
            },
        }


def probe_media(path: str | Path) -> MediaInfo:
    p = Path(path)
    if not p.exists():
        raise MediaError(f"Файл не найден: {p}")
    data = run_ffprobe_json(p)
    fmt = data.get("format", {}) or {}
    streams_raw = data.get("streams", []) or []
    streams: list[StreamInfo] = []
    for s in streams_raw:
        streams.append(
            StreamInfo(
                index=int(s.get("index", 0)),
                codec_type=str(s.get("codec_type", "unknown")),
                codec_name=s.get("codec_name"),
                width=s.get("width"),
                height=s.get("height"),
                pix_fmt=s.get("pix_fmt"),
                avg_frame_rate=_parse_rate(s.get("avg_frame_rate")),
                r_frame_rate=_parse_rate(s.get("r_frame_rate")),
                nb_frames=int(s["nb_frames"]) if str(s.get("nb_frames", "")).isdigit() else None,
                duration=float(s["duration"]) if s.get("duration") not in (None, "N/A") else None,
                sample_rate=int(s["sample_rate"]) if str(s.get("sample_rate", "")).isdigit() else None,
                channels=s.get("channels"),
                bit_rate=int(s["bit_rate"]) if str(s.get("bit_rate", "")).isdigit() else None,
                tags=s.get("tags") or {},
            )
        )

    duration = None
    if fmt.get("duration") not in (None, "N/A"):
        try:
            duration = float(fmt["duration"])
        except Exception:
            duration = None
    # Фоллбек: длительность из видео/аудио потока
    if duration is None:
        for s in streams:
            if s.duration:
                duration = s.duration
                break

    return MediaInfo(
        path=p,
        format_name=fmt.get("format_name"),
        duration=duration,
        size_bytes=int(fmt["size"]) if str(fmt.get("size", "")).isdigit() else None,
        bit_rate=int(fmt["bit_rate"]) if str(fmt.get("bit_rate", "")).isdigit() else None,
        streams=streams,
    )
