from __future__ import annotations

from pathlib import Path

from fragflow.engine.media.ingest import discover_video_inputs, load_clips
from fragflow.engine.media.probe import probe_media


def test_probe_media_returns_video_and_audio() -> None:
    root = Path(__file__).resolve().parents[2]
    clip = root / "assets" / "test_media" / "clips" / "clip_01.mp4"
    assert clip.exists(), "Сначала сгенерируйте тестовые медиа (cli.py make-test-media)"

    info = probe_media(clip)
    assert info.has_video
    assert info.has_audio
    assert info.width == 1280
    assert info.height == 720
    assert info.duration is not None and 5.5 < info.duration < 6.5
    assert info.fps is not None and 29.0 < info.fps < 31.0


def test_discover_and_load_clips() -> None:
    root = Path(__file__).resolve().parents[2]
    clips_dir = root / "assets" / "test_media" / "clips"
    paths = discover_video_inputs(clips_dir)
    assert len(paths) == 3

    clips = load_clips(paths)
    assert len(clips) == 3
    assert all(c.info.has_video for c in clips)
    assert sum(c.duration for c in clips) > 15
