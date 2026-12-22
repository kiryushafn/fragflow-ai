from __future__ import annotations

import json
import subprocess
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Literal

from fragflow.core.exceptions import MediaError, RenderCancelled, RenderError
from fragflow.core.logging import get_logger
from fragflow.engine.encoding import choose_video_encoder
from fragflow.engine.media.probe import probe_media
from fragflow.engine.timeline import Timeline, validate_timeline

logger = get_logger(__name__)

ProgressCallback = Callable[[float, int], None]


def _even(x: int) -> int:
    return x if x % 2 == 0 else x + 1


def _build_timeline_filter(
    timeline: Timeline,
    clip_inputs: dict[str, int],
    clip_has_audio: dict[str, bool],
    music_input_index: int | None,
) -> tuple[str, str, str]:
    filters: list[str] = []
    w, h = _even(timeline.width), _even(timeline.height)
    fps = timeline.fps

    # Сколько раз используется каждый клип
    usage_count: dict[str, int] = defaultdict(int)
    for seg in timeline.segments:
        usage_count[seg.clip_path] += 1

    # Разветвляем входные потоки, чтобы один клип можно было использовать в нескольких сегментах
    v_sources: dict[str, list[str]] = {}
    a_sources: dict[str, list[str]] = {}
    for clip_path, idx in clip_inputs.items():
        count = usage_count.get(clip_path, 0)
        if count <= 0:
            continue
        if count == 1:
            v_sources[clip_path] = [f"[{idx}:v]"]
        else:
            labels = [f"[vsrc{idx}_{j}]" for j in range(count)]
            filters.append(f"[{idx}:v]split={count}" + "".join(labels))
            v_sources[clip_path] = labels
        if clip_has_audio.get(clip_path):
            if count == 1:
                a_sources[clip_path] = [f"[{idx}:a]"]
            else:
                labels = [f"[asrc{idx}_{j}]" for j in range(count)]
                filters.append(f"[{idx}:a]asplit={count}" + "".join(labels))
                a_sources[clip_path] = labels

    v_labels: list[str] = []
    a_labels: list[str] = []
    occurrence: dict[str, int] = defaultdict(int)

    for i, seg in enumerate(timeline.segments):
        clip_path = seg.clip_path
        occ = occurrence[clip_path]
        occurrence[clip_path] += 1
        duration = max(0.05, seg.source_out - seg.source_in)
        v_label = f"v{i}"
        a_label = f"a{i}"

        v_src = v_sources[clip_path][occ]
        filters.append(
            f"{v_src}trim=start={seg.source_in:.6f}:duration={duration:.6f},setpts=PTS-STARTPTS,"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p[{v_label}]"
        )
        if clip_has_audio.get(clip_path):
            a_src = a_sources[clip_path][occ]
            filters.append(
                f"{a_src}atrim=start={seg.source_in:.6f}:duration={duration:.6f},asetpts=PTS-STARTPTS,"
                f"aformat=sample_rates=48000:channel_layouts=stereo[{a_label}]"
            )
        else:
            filters.append(
                f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                f"atrim=duration={duration:.6f},asetpts=PTS-STARTPTS[{a_label}]"
            )
        v_labels.append(f"[{v_label}]")
        a_labels.append(f"[{a_label}]")

    concat_inputs = "".join(v + a for v, a in zip(v_labels, a_labels))
    filters.append(f"{concat_inputs}concat=n={len(timeline.segments)}:v=1:a=1[vcat][acat]")

    out_v = "[vcat]"
    out_a = "[acat]"
    default_game_volume = 0.35 if (music_input_index is not None and timeline.music) else 0.90
    game_audio_volume = float(timeline.metadata.get("game_audio_volume", default_game_volume))
    if music_input_index is not None and timeline.music:
        music_start = float(timeline.music.get("start", 0.0))
        duration = timeline.duration
        fade_start = max(0.0, duration - 0.5)
        filters.append(
            f"[{music_input_index}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"atrim=start={music_start:.6f}:duration={duration:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fade_start:.6f}:d=0.5[music]"
        )
        filters.append(
            f"[acat]volume={game_audio_volume:.4f}[gameaud];"
            "[music]volume=0.90[musicv];"
            "[gameaud][musicv]amix=inputs=2:duration=first:dropout_transition=2,"
            "alimiter=limit=0.95[aout]"
        )
        out_a = "[aout]"
    else:
        filters.append(f"[acat]volume={game_audio_volume if game_audio_volume > 0 else 0.0:.4f}[aout]")
        out_a = "[aout]"

    return ";".join(filters), out_v, out_a


def _run_ffmpeg_process(
    cmd: list[str],
    duration: float,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    """Запускает FFmpeg с разбором -progress pipe:1 и поддержкой отмены."""
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Рендер отменён пользователем")
    full_cmd = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
    proc = subprocess.Popen(
        full_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    tail: list[str] = []
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if line:
                tail.append(line)
                if len(tail) > 120:
                    tail = tail[-120:]
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                raise RenderCancelled("Рендер отменён пользователем")

            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                value = line.split("=", 1)[1].strip()
                try:
                    out_seconds = float(value) / 1_000_000.0
                except ValueError:
                    continue
                if progress_callback is not None and duration > 0:
                    progress_callback(max(0.0, min(1.0, out_seconds / duration)), 0)
            elif line.startswith("frame="):
                # frame обновляется отдельно; прогресс по времени уже даёт долю
                continue
            elif line == "progress=end":
                if progress_callback is not None:
                    progress_callback(1.0, 0)
        returncode = proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Рендер отменён пользователем")
    if returncode != 0:
        detail = "\n".join(tail[-40:])
        raise RenderError(f"Ошибка рендера таймлайна FFmpeg ({returncode}):\n{detail}")


def render_timeline(
    timeline: Timeline | dict[str, Any],
    output_path: str | Path,
    use_nvenc: Literal["auto", "on", "off"] = "auto",
    crf: int = 23,
    audio_bitrate: str = "192k",
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Рендерит таймлайн в MP4. Таймлайн должен содержать абсолютные пути к клипам."""
    if isinstance(timeline, dict):
        timeline = Timeline.from_dict(timeline)

    errors = validate_timeline(timeline)
    if errors:
        raise RenderError("Некорректный таймлайн: " + "; ".join(errors))
    if not timeline.segments:
        raise RenderError("Таймлайн пуст")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    # Уникальные клипы в порядке первого появления
    clip_inputs: dict[str, int] = {}
    clip_has_audio: dict[str, bool] = {}
    input_paths: list[str] = []
    for seg in timeline.segments:
        p = Path(seg.clip_path)
        if not p.exists():
            raise MediaError(f"Файл клипа не найден: {p}")
        key = str(p.resolve())
        if key not in clip_inputs:
            clip_inputs[key] = len(input_paths)
            input_paths.append(key)
            info = probe_media(p)
            if not info.has_video:
                raise MediaError(f"В клипе нет видео: {p}")
            clip_has_audio[key] = info.has_audio

    music_index: int | None = None
    if timeline.music and timeline.music.get("path"):
        music_path = Path(str(timeline.music["path"]))
        if not music_path.exists():
            raise MediaError(f"Музыкальный файл не найден: {music_path}")
        music_index = len(input_paths)
        input_paths.append(str(music_path.resolve()))

    filter_complex, out_v, out_a = _build_timeline_filter(
        timeline, clip_inputs, clip_has_audio, music_index
    )

    cmd: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    for p in input_paths:
        cmd += ["-i", p]
    cmd += [
        "-filter_complex",
        filter_complex,
        "-map",
        out_v,
        "-map",
        out_a,
        *choose_video_encoder(use_nvenc, crf=crf),
        "-c:a",
        "aac",
        "-b:a",
        audio_bitrate,
        "-movflags",
        "+faststart",
        "-pix_fmt",
        "yuv420p",
        "-t",
        f"{timeline.duration:.6f}",
        str(out),
    ]

    logger.info("Рендер таймлайна: %s сегментов -> %s", len(timeline.segments), out)
    _run_ffmpeg_process(cmd, timeline.duration, progress_callback=progress_callback, cancel_event=cancel_event)
    if not out.exists() or out.stat().st_size == 0:
        raise RenderError("Выходной файл не создан или пустой")

    result_info = probe_media(out)
    report = {
        "ok": True,
        "output": str(out.resolve()),
        "timeline": {
            "duration": timeline.duration,
            "fps": timeline.fps,
            "width": timeline.width,
            "height": timeline.height,
            "style": timeline.style,
            "seed": timeline.seed,
            "segments": len(timeline.segments),
            "music": timeline.music,
            "warnings": timeline.metadata.get("warnings", []),
        },
        "result": result_info.summary(),
    }
    report_path = out.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
