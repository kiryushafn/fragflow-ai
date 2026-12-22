from __future__ import annotations

from pathlib import Path

from fragflow.engine.media.probe import probe_media
from fragflow.engine.rendering.basic import RenderOptions, render_basic_montage


def test_basic_render_creates_valid_mp4(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    clips_dir = root / "assets" / "test_media" / "clips"
    music = root / "assets" / "test_media" / "music" / "test_track.wav"
    assert clips_dir.exists() and music.exists()

    out = tmp_path / "out.mp4"
    report = render_basic_montage(
        clips_dir,
        out,
        RenderOptions(
            target_width=1280,
            target_height=720,
            fps=30,
            max_duration_seconds=8.0,
            music_path=music,
            game="generic",
            style="clean",
            use_nvenc="off",  # детерминированнее для CI/локального теста
        ),
    )

    assert out.exists()
    assert out.stat().st_size > 10_000
    assert report["ok"] is True

    info = probe_media(out)
    assert info.has_video
    assert info.has_audio
    assert info.width == 1280
    assert info.height == 720
    assert info.duration is not None
    # допускаем небольшую погрешность контейнера/кодирования
    assert 7.5 <= info.duration <= 8.5
