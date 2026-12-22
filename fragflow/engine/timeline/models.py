from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class TimelineSegment:
    clip_id: str
    clip_path: str
    source_in: float
    source_out: float
    timeline_in: float
    timeline_out: float
    source_event: float | None = None
    target_beat: float | None = None
    speed_curve: list[dict[str, float]] = field(default_factory=list)
    effects: list[dict[str, Any]] = field(default_factory=list)
    transition: dict[str, Any] = field(default_factory=lambda: {"type": "cut"})
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return max(0.0, self.timeline_out - self.timeline_in)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "clip_path": self.clip_path,
            "source_in": round(self.source_in, 4),
            "source_out": round(self.source_out, 4),
            "timeline_in": round(self.timeline_in, 4),
            "timeline_out": round(self.timeline_out, 4),
            "source_event": round(self.source_event, 4) if self.source_event is not None else None,
            "target_beat": round(self.target_beat, 4) if self.target_beat is not None else None,
            "speed_curve": self.speed_curve,
            "effects": self.effects,
            "transition": self.transition,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TimelineSegment":
        return cls(
            clip_id=str(data["clip_id"]),
            clip_path=str(data["clip_path"]),
            source_in=float(data["source_in"]),
            source_out=float(data["source_out"]),
            timeline_in=float(data["timeline_in"]),
            timeline_out=float(data["timeline_out"]),
            source_event=float(data["source_event"]) if data.get("source_event") is not None else None,
            target_beat=float(data["target_beat"]) if data.get("target_beat") is not None else None,
            speed_curve=list(data.get("speed_curve") or []),
            effects=list(data.get("effects") or []),
            transition=dict(data.get("transition") or {"type": "cut"}),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(slots=True)
class Timeline:
    version: int
    duration: float
    fps: int
    style: str
    seed: int
    game: str
    width: int
    height: int
    segments: list[TimelineSegment] = field(default_factory=list)
    music: dict[str, Any] | None = None
    tracks: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "duration": round(self.duration, 4),
            "fps": self.fps,
            "style": self.style,
            "seed": self.seed,
            "game": self.game,
            "width": self.width,
            "height": self.height,
            "music": self.music,
            "tracks": self.tracks,
            "segments": [s.to_dict() for s in self.segments],
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Timeline":
        return cls(
            version=int(data.get("version", 1)),
            duration=float(data["duration"]),
            fps=int(data["fps"]),
            style=str(data.get("style", "clean")),
            seed=int(data.get("seed", 0)),
            game=str(data.get("game", "generic")),
            width=int(data["width"]),
            height=int(data["height"]),
            segments=[TimelineSegment.from_dict(s) for s in data.get("segments", [])],
            music=data.get("music"),
            tracks=dict(data.get("tracks") or {}),
            metadata=dict(data.get("metadata") or {}),
        )


def validate_timeline(timeline: Timeline, tolerance: float = 0.002) -> list[str]:
    """Проверяет математическую корректность таймлайна. Возвращает список проблем."""
    errors: list[str] = []
    if timeline.duration <= 0:
        errors.append("Длительность таймлайна должна быть положительной")
    if timeline.duration > 90.0 + tolerance:
        errors.append(f"Длительность {timeline.duration:.3f} превышает 90 секунд")
    if timeline.fps <= 0:
        errors.append("FPS должен быть положительным")
    if not timeline.segments:
        errors.append("Таймлайн не содержит сегментов")
        return errors

    expected_start = 0.0
    for i, seg in enumerate(timeline.segments):
        if abs(seg.timeline_in - expected_start) > tolerance:
            errors.append(
                f"Сегмент {i}: разрыв/перекрытие таймлайна ({seg.timeline_in:.4f} != {expected_start:.4f})"
            )
        if seg.timeline_out <= seg.timeline_in:
            errors.append(f"Сегмент {i}: timeline_out <= timeline_in")
        if seg.source_out <= seg.source_in:
            errors.append(f"Сегмент {i}: source_out <= source_in")
        if seg.source_in < -tolerance:
            errors.append(f"Сегмент {i}: source_in < 0")
        if seg.target_beat is not None:
            if seg.target_beat < seg.timeline_in - tolerance or seg.target_beat > seg.timeline_out + tolerance:
                errors.append(f"Сегмент {i}: target_beat вне сегмента")
        expected_start = seg.timeline_out

    if abs(expected_start - timeline.duration) > tolerance:
        errors.append(
            f"Конец таймлайна {expected_start:.4f} не совпадает с duration {timeline.duration:.4f}"
        )
    return errors
