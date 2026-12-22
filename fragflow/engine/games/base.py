from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from fragflow.engine.analysis import ClipAnalysis
from fragflow.engine.events import GameEvent


class BaseGameDetector(ABC):
    """Единый интерфейс игрового детектора.

    Специализированные детекторы могут переопределять методы. Если
    специализированной модели нет, generic-детектор использует
    универсальную эвристику и честно помечает события.
    """

    game: str = "generic"

    @abstractmethod
    def analyze_clip(self, path: str | Path, clip_id: str | None = None) -> ClipAnalysis:
        ...

    @abstractmethod
    def detect_events(self, path: str | Path, clip_id: str | None = None) -> list[GameEvent]:
        ...

    def detect_kills(self, path: str | Path) -> list[GameEvent]:
        """Точное распознавание убийств требует специализированной модели/индикаторов."""
        return []

    def detect_action_peaks(self, path: str | Path, clip_id: str | None = None) -> list[GameEvent]:
        return self.detect_events(path, clip_id)

    def detect_hud_regions(self, path: str | Path) -> list[dict[str, Any]]:
        """Возвращает найденные HUD-области. Для generic — пустой список."""
        return []

    def get_safe_crop_regions(self, path: str | Path) -> list[dict[str, float]]:
        """Безопасные области кадрирования. По умолчанию — весь кадр."""
        return [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}]

    def estimate_main_event(self, analysis: ClipAnalysis) -> GameEvent | None:
        return analysis.main_event

    def calculate_event_confidence(self, event: GameEvent) -> float:
        return float(event.confidence)
