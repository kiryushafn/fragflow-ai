from __future__ import annotations

from pathlib import Path

import numpy as np

from fragflow.engine.music import analyze_music, choose_music_window


def test_music_analysis_detects_known_bpm_and_beats() -> None:
    root = Path(__file__).resolve().parents[2]
    track = root / "assets" / "test_media" / "music" / "test_track.wav"
    music = analyze_music(track, target_duration=12.0)

    assert 125.0 <= music.bpm <= 131.0, f"Ожидался BPM ~128, получено {music.bpm}"
    assert music.bpm_confidence > 0.5
    assert len(music.beats) >= 20
    assert len(music.downbeats) >= 4
    assert len(music.sections) >= 2

    beat_times = np.asarray([b.time for b in music.beats], dtype=np.float64)
    spacing = float(np.median(np.diff(beat_times)))
    expected_spacing = 60.0 / music.bpm
    assert abs(spacing - expected_spacing) < 0.05

    assert music.selected_window is not None
    window = music.selected_window
    assert abs((window["end"] - window["start"]) - 12.0) < 0.1
    assert window["start"] >= 0.0
    assert window["end"] <= music.duration + 1e-6


def test_choose_music_window_clamps_to_track_length() -> None:
    root = Path(__file__).resolve().parents[2]
    track = root / "assets" / "test_media" / "music" / "test_track.wav"
    music = analyze_music(track)
    window = choose_music_window(music, 999.0)
    assert window["start"] == 0.0
    assert abs(window["end"] - music.duration) < 0.05
