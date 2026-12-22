from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from fragflow.engine.analysis import AnalysisWeights, ClipAnalysis, analyze_clip
from fragflow.engine.events import GameEvent
from fragflow.engine.games.base import BaseGameDetector

DEFAULT_CONFIG = Path(__file__).with_name("config.yaml")


class GenericGameDetector(BaseGameDetector):
    """Универсальный детектор: движение + звук + визуальные пики."""

    game = "generic"

    def __init__(self, game: str = "generic", config_path: str | Path | None = None) -> None:
        self.game = game
        self.config = self._load_config(config_path or DEFAULT_CONFIG)
        analysis_cfg = self.config.get("analysis", {}) or {}
        weights_cfg = analysis_cfg.get("weights", {}) or {}
        self.weights = AnalysisWeights(
            motion=float(weights_cfg.get("motion", 0.30)),
            center_motion=float(weights_cfg.get("center_motion", 0.18)),
            optical_flow=float(weights_cfg.get("optical_flow", 0.12)),
            audio_rms=float(weights_cfg.get("audio_rms", 0.15)),
            audio_onset=float(weights_cfg.get("audio_onset", 0.15)),
            flash=float(weights_cfg.get("flash", 0.10)),
        )
        self.analysis_fps = float(analysis_cfg.get("analysis_fps", 12))
        self.max_analysis_width = int(analysis_cfg.get("max_analysis_width", 240))
        self.max_events = int(analysis_cfg.get("max_events", 6))
        self.confidence_threshold = float(self.config.get("event_confidence_threshold", 0.35))

    @staticmethod
    def _load_config(path: str | Path) -> dict[str, Any]:
        p = Path(path)
        if not p.exists():
            return {}
        with p.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return data if isinstance(data, dict) else {}

    def analyze_clip(self, path: str | Path, clip_id: str | None = None) -> ClipAnalysis:
        return analyze_clip(
            path,
            clip_id=clip_id,
            analysis_fps=self.analysis_fps,
            max_analysis_width=self.max_analysis_width,
            weights=self.weights,
            max_events=self.max_events,
        )

    def detect_events(self, path: str | Path, clip_id: str | None = None) -> list[GameEvent]:
        analysis = self.analyze_clip(path, clip_id=clip_id)
        return [e for e in analysis.events if e.confidence >= self.confidence_threshold]

    def detect_kills(self, path: str | Path) -> list[GameEvent]:
        # Честно: без специализированной модели/игровых индикаторов kill не определяется.
        return []
