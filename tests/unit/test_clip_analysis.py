from __future__ import annotations

from pathlib import Path

from fragflow.engine.analysis import analyze_clip
from fragflow.engine.games import get_detector, normalize_game


def test_universal_analysis_finds_known_visual_audio_event() -> None:
    root = Path(__file__).resolve().parents[2]
    clip = root / "assets" / "test_media" / "clips" / "clip_01.mp4"
    analysis = analyze_clip(clip, clip_id="clip_001")

    assert analysis.main_event is not None
    event = analysis.main_event
    # В синтетическом клипе вспышка и звуковой импульс находятся на 3.2 c
    assert abs(event.timestamp - 3.2) <= 0.5, f"Пик найден на {event.timestamp:.3f}s"
    assert event.event_type in {"action_peak", "movement_peak", "unknown"}
    assert event.event_type not in {"kill", "headshot"}
    assert event.confidence > 0.3
    assert event.intensity > 0.2
    assert analysis.recommended_in <= event.timestamp <= analysis.recommended_out
    assert 0.0 <= analysis.recommended_in < analysis.recommended_out <= analysis.duration
    assert len(analysis.events) >= 1
    assert analysis.metadata["weights"]


def test_game_registry_uses_honest_generic_fallback() -> None:
    detector = get_detector("cs2")
    assert detector.game == "cs2"
    assert normalize_game("Counter-Strike 2") == "cs2"
    assert normalize_game("unknown_game") == "generic"
    # Специализированной модели нет — kill не должен выдумываться
    root = Path(__file__).resolve().parents[2]
    clip = root / "assets" / "test_media" / "clips" / "clip_01.mp4"
    assert detector.detect_kills(clip) == []
