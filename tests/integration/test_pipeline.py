from __future__ import annotations

import threading
from pathlib import Path

import pytest

from fragflow.core.exceptions import RenderCancelled
from fragflow.engine.media.probe import probe_media
from fragflow.engine.pipeline import MontageRequest, run_auto_montage


def _request(root: Path, duration: float = 6.0) -> MontageRequest:
    clips_dir = root / "assets" / "test_media" / "clips"
    return MontageRequest(
        clips=[str(clips_dir / f"clip_0{i}.mp4") for i in (1, 2, 3)],
        music=str(root / "assets" / "test_media" / "music" / "test_track.wav"),
        game="cs2",
        style="clean",
        duration=duration,
        width=1280,
        height=720,
        fps=30,
        seed=42,
        use_nvenc="off",
    )


def test_auto_montage_pipeline_real_render_and_artifacts(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    work = tmp_path / "job"
    progress: list[tuple[float, str]] = []
    result = run_auto_montage(
        _request(root),
        work,
        progress_callback=lambda fraction, stage: progress.append((fraction, stage)),
    )

    out = Path(result["output"])
    assert result["ok"] is True
    assert out == (work / "result.mp4").resolve()
    assert out.is_file() and out.stat().st_size > 10_000
    assert result["size_bytes"] == out.stat().st_size
    assert result["width"] == 1280 and result["height"] == 720 and result["fps"] == 30
    assert result["game"] == "cs2" and result["style"] == "clean"
    assert 0 < result["duration"] <= 6.0 + 0.05
    assert result["segments"] >= 1
    assert isinstance(result["warnings"], list)

    info = probe_media(out)
    assert info.has_video and info.has_audio
    assert info.width == 1280 and info.height == 720
    assert info.video and info.video.codec_name == "h264"
    assert info.audio and info.audio.codec_name == "aac"
    assert info.duration is not None and abs(info.duration - result["duration"]) <= 0.35

    artifacts = work / "artifacts"
    for name in (
        "video_analysis.json",
        "music_analysis.json",
        "events.json",
        "timeline.json",
        "project.json",
        "render_report.json",
    ):
        assert (artifacts / name).is_file(), name
    assert (work / "result.report.json").is_file()

    # Прогресс должен быть неубывающим, с этапами и финальными 100%.
    fractions = [f for f, _ in progress]
    assert fractions == sorted(fractions)
    assert fractions[-1] == 1.0
    assert any("Анализ клипа" in s for _, s in progress)
    assert any("Рендер видео" in s for _, s in progress)


def test_auto_montage_pipeline_respects_pre_set_cancel(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    cancel_event = threading.Event()
    cancel_event.set()
    work = tmp_path / "cancel_job"
    with pytest.raises(RenderCancelled):
        run_auto_montage(_request(root), work, cancel_event=cancel_event)
    assert not (work / "result.mp4").exists()


def test_auto_montage_pipeline_without_music_reports_warning(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    request = _request(root)
    request.music = None
    request.duration = 4.0
    request.use_nvenc = "off"
    result = run_auto_montage(request, tmp_path / "nomusic")
    assert result["ok"] is True
    assert Path(result["output"]).is_file()
    assert any("Музыка не передана" in w for w in result["warnings"])
    assert (tmp_path / "nomusic" / "artifacts" / "music_analysis.json").read_text(encoding="utf-8").strip() == "null"
