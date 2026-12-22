from __future__ import annotations

from pathlib import Path

from fragflow.engine.analysis import analyze_clip
from fragflow.engine.media.probe import probe_media
from fragflow.engine.music import analyze_music
from fragflow.engine.rendering.timeline_render import render_timeline
from fragflow.engine.timeline import plan_timeline


def test_timeline_render_creates_valid_mp4(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    clips_dir = root / "assets" / "test_media" / "clips"
    analyses = [
        analyze_clip(clips_dir / f"clip_0{i}.mp4", clip_id=f"clip_00{i}")
        for i in (1, 2, 3)
    ]
    music = analyze_music(root / "assets" / "test_media" / "music" / "test_track.wav", target_duration=6.0)
    timeline = plan_timeline(
        analyses,
        music,
        target_duration=6.0,
        style="clean",
        seed=42,
        fps=30,
        width=1280,
        height=720,
        game="generic",
        order_mode="preserve",
    )

    out = tmp_path / "timeline_out.mp4"
    report = render_timeline(timeline, out, use_nvenc="off")
    assert out.exists()
    assert out.stat().st_size > 10_000
    assert report["ok"] is True

    info = probe_media(out)
    assert info.has_video and info.has_audio
    assert info.width == 1280 and info.height == 720
    assert info.fps is not None and 29.0 < info.fps < 31.0
    assert info.duration is not None
    assert abs(info.duration - timeline.duration) <= 0.35
