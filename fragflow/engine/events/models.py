from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

EventType = Literal[
    "kill",
    "headshot",
    "double_kill",
    "multi_kill",
    "elimination",
    "knockdown",
    "victory",
    "ability",
    "teamfight",
    "explosion",
    "action_peak",
    "movement_peak",
    "unknown",
]


@dataclass(slots=True)
class GameEvent:
    """Событие клипа. Для универсального детектора используются action_peak/movement_peak."""

    id: str
    clip_id: str
    timestamp: float
    event_type: EventType
    confidence: float
    intensity: float
    position: dict[str, float] = field(default_factory=lambda: {"x": 0.5, "y": 0.5})
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "clip_id": self.clip_id,
            "timestamp": round(self.timestamp, 4),
            "event_type": self.event_type,
            "confidence": round(self.confidence, 4),
            "intensity": round(self.intensity, 4),
            "position": {"x": round(self.position.get("x", 0.5), 4), "y": round(self.position.get("y", 0.5), 4)},
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GameEvent":
        return cls(
            id=str(data["id"]),
            clip_id=str(data["clip_id"]),
            timestamp=float(data["timestamp"]),
            event_type=data.get("event_type", "unknown"),
            confidence=float(data.get("confidence", 0.0)),
            intensity=float(data.get("intensity", 0.0)),
            position=dict(data.get("position") or {"x": 0.5, "y": 0.5}),
            metadata=dict(data.get("metadata") or {}),
        )
