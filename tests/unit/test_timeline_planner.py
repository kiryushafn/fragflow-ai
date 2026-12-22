from __future__ import annotations

from pathlib import Path

from fragflow.engine.analysis import analyze_clip
from fragflow.engine.music import analyze_music
from fragflow.engine.timeline import plan_timeline, validate_timeline


def _load_inputs() -> tuple[list, object]:
    root = Path(__file__).resolve().parents[2]
    clips_dir = root / "assets" / "test_media" / "clips"
    analyses = [
        analyze_clip(clips_dir / f"clip_0{i}.mp4", clip_id=f"clip_00{i}")
        for i in (1, 2, 3)
    ]
    music = analyze_music(root / "assets" / "test_media" / "music" / "test_track.wav", target_duration=12.0)
    return analyses, music


def test_timeline_is_valid_contiguous_and_synced() -> None:
    analyses, music = _load_inputs()
    timeline = plan_timeline(
        analyses,
        music,
        target_duration=12.0,
        style="clean",
        seed=42,
        fps=30,
        width=1280,
        height=720,
        game="generic",
        order_mode="auto",
    )

    assert validate_timeline(timeline) == []
    assert timeline.duration <= 12.0 + 1e-6
    assert timeline.duration >= 8.0
    assert len(timeline.segments) == 3
    assert timeline.music is not None
    assert timeline.metadata["max_sync_error_seconds"] <= 1.0 / 30.0 + 1e-6

    for seg in timeline.segments:
        assert seg.source_in >= 0.0
        assert seg.source_out <= 6.0 + 1e-6
        assert seg.source_event is not None and seg.target_beat is not None
        source_offset = seg.source_event - seg.source_in
        timeline_offset = seg.target_beat - seg.timeline_in
        assert abs(source_offset - timeline_offset) <= 1.0 / 30.0 + 1e-6


def test_same_seed_reproduces_same_plan_and_preserve_order_works() -> None:
    analyses, music = _load_inputs()
    kwargs = dict(target_duration=12.0, style="clean", seed=19402, fps=30, width=1280, height=720, game="generic")
    t1 = plan_timeline(analyses, music, order_mode="auto", **kwargs)
    t2 = plan_timeline(analyses, music, order_mode="auto", **kwargs)
    assert t1.to_dict() == t2.to_dict()

    preserved = plan_timeline(analyses, music, order_mode="preserve", **kwargs)
    assert [s.clip_id for s in preserved.segments] == ["clip_001", "clip_002", "clip_003"]


def test_timeline_without_music_uses_fallback_grid() -> None:
    analyses, _ = _load_inputs()
    timeline = plan_timeline(
        analyses,
        None,
        target_duration=6.0,
        style="clean",
        seed=7,
        fps=30,
        width=1280,
        height=720,
        order_mode="preserve",
    )
    assert validate_timeline(timeline) == []
    assert timeline.duration <= 6.0 + 1e-6
    assert timeline.music is None
    assert timeline.metadata["warnings"]
