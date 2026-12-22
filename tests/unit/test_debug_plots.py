from __future__ import annotations

from pathlib import Path

from fragflow.engine.analysis import analyze_clip
from fragflow.engine.music import analyze_music
from fragflow.engine.quality import generate_debug_svg
from fragflow.engine.timeline import plan_timeline


def test_debug_svg_generation(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    clips_dir = root / "assets" / "test_media" / "clips"
    analyses = [
        analyze_clip(clips_dir / f"clip_0{i}.mp4", clip_id=f"clip_00{i}")
        for i in (1, 2, 3)
    ]
    music = analyze_music(root / "assets" / "test_media" / "music" / "test_track.wav", target_duration=6.0)
    timeline = plan_timeline(analyses, music, target_duration=6.0, fps=30, width=1280, height=720)

    out = tmp_path / "debug.svg"
    result = generate_debug_svg(
        [a.to_dict() for a in analyses],
        music.to_dict(),
        timeline.to_dict(),
        out,
    )
    assert result == out
    text = out.read_text(encoding="utf-8")
    assert "<svg" in text
    assert "FRAGFLOW debug timeline" in text
    assert "clip_001" in text
