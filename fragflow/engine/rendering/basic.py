from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fragflow.core.exceptions import MediaError, RenderError
from fragflow.core.logging import get_logger
from fragflow.engine.encoding import choose_video_encoder
from fragflow.engine.media.ffmpeg import run_command
from fragflow.engine.media.ingest import ClipSource, discover_video_inputs, load_clips
from fragflow.engine.media.probe import probe_media

logger = get_logger(__name__)


@dataclass(slots=True)
class RenderOptions:
    target_width: int = 1280
    target_height: int = 720
    fps: int = 30
    max_duration_seconds: float = 30.0
    music_path: Path | None = None
    game: str = "generic"
    style: str = "clean"
    seed: int = 42
    use_nvenc: Literal["auto", "on", "off"] = "auto"
    crf: int = 23
    preset: str = "medium"
    audio_bitrate: str = "192k"


def parse_resolution(value: str) -> tuple[int, int]:
    v = value.lower().replace(" ", "")
    if "x" in v:
        w, h = v.split("x", 1)
        return int(w), int(h)
    presets = {
        "720p": (1280, 720),
        "1080p": (1920, 1080),
        "1440p": (2560, 1440),
        "2160p": (3840, 2160),
    }
    if v not in presets:
        raise ValueError(f"Неизвестное разрешение: {value}")
    return presets[v]


def _even(x: int) -> int:
    return x if x % 2 == 0 else x + 1


def _build_filter_complex(clips: list[ClipSource], opts: RenderOptions, include_music: bool) -> tuple[str, str, str]:
    """Строит filter_complex для нормализации, обрезки по бюджету времени, склейки и аудио."""
    # Распределяем длительность поровну по клипам (базовый Phase 1 монтаж)
    n = len(clips)
    per_clip = opts.max_duration_seconds / n
    # Ограничиваем per_clip реальной длительностью клипов; если клип короче, берем его целиком
    # и перераспределяем остаток грубо вторым проходом.
    allocations: list[float] = []
    remaining = opts.max_duration_seconds
    # Первый проход: минимумы
    min_take = []
    for c in clips:
        take = min(per_clip, c.duration)
        min_take.append(take)
    # Если сумма меньше лимита - увеличиваем пропорционально где есть запас
    total = sum(min_take)
    if total < opts.max_duration_seconds - 0.01:
        extra = opts.max_duration_seconds - total
        # distribute extra to clips with room
        room = [max(0.0, c.duration - t) for c, t in zip(clips, min_take)]
        room_total = sum(room)
        allocations = min_take[:]
        if room_total > 0:
            for i in range(n):
                add = extra * (room[i] / room_total)
                allocations[i] = min(clips[i].duration, allocations[i] + add)
    else:
        # Нужно ужать до max_duration_seconds
        scale = opts.max_duration_seconds / total if total > 0 else 1.0
        allocations = [t * scale for t in min_take]

    # Гарантируем итоговую длительность <= лимита (с небольшой плавающей погрешностью)
    # и ненулевые сегменты
    fixed: list[float] = []
    acc = 0.0
    for i, a in enumerate(allocations):
        a = max(0.2, min(a, clips[i].duration))
        # последний клип подгоняем под лимит
        if i == n - 1:
            a = max(0.2, min(a, opts.max_duration_seconds - acc, clips[i].duration))
        fixed.append(a)
        acc += a
    # Если перебрали из-за min 0.2 - масштабируем вниз
    if acc > opts.max_duration_seconds and acc > 0:
        scale = opts.max_duration_seconds / acc
        fixed = [max(0.1, x * scale) for x in fixed]

    w, h = _even(opts.target_width), _even(opts.target_height)
    fps = opts.fps

    filters: list[str] = []
    v_labels: list[str] = []
    a_labels: list[str] = []

    for i, (clip, dur) in enumerate(zip(clips, fixed)):
        # Берем начало клипа (Phase 1). В Phase 2 здесь будет выбранный highlight-отрезок.
        start = 0.0
        # безопасный старт/длительность
        if clip.duration <= dur + 0.05:
            start = 0.0
            dur = max(0.1, clip.duration)
        v_lbl = f"v{i}"
        a_lbl = f"a{i}"
        filters.append(
            f"[{i}:v]trim=start={start:.3f}:duration={dur:.3f},setpts=PTS-STARTPTS,"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p[{v_lbl}]"
        )
        if clip.info.has_audio:
            filters.append(
                f"[{i}:a]atrim=start={start:.3f}:duration={dur:.3f},asetpts=PTS-STARTPTS,"
                f"aformat=sample_rates=48000:channel_layouts=stereo[{a_lbl}]"
            )
        else:
            filters.append(
                f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                f"atrim=duration={dur:.3f},asetpts=PTS-STARTPTS[{a_lbl}]"
            )
        v_labels.append(f"[{v_lbl}]")
        a_labels.append(f"[{a_lbl}]")

    concat_inputs = "".join(v + a for v, a in zip(v_labels, a_labels))
    filters.append(f"{concat_inputs}concat=n={n}:v=1:a=1[vcat][acat]")

    out_v = "[vcat]"
    out_a = "[acat]"
    if include_music:
        music_idx = n
        # Зацикливаем музыку при необходимости, подрезаем под видео, делаем лёгкий fadeout
        total_dur = sum(fixed)
        fade_out_start = max(0.0, total_dur - 0.5)
        filters.append(
            f"[{music_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,aloop=loop=-1:size=200000000,"
            f"atrim=duration={total_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fade_out_start:.3f}:d=0.5[music]"
        )
        # Микс: музыка громче, оригинальный звук клипов тише (базовый микс Phase 1)
        filters.append(
            "[acat]volume=0.35[gameaud];"
            "[music]volume=0.90[musicv];"
            "[gameaud][musicv]amix=inputs=2:duration=first:dropout_transition=2,alimiter=limit=0.95[aout]"
        )
        out_a = "[aout]"

    return ";".join(filters), out_v, out_a


def render_basic_montage(
    input_path: str | Path,
    output_path: str | Path,
    options: RenderOptions | None = None,
) -> dict:
    """Базовый монтаж Phase 1: склейка клипов + музыка + экспорт MP4."""
    opts = options or RenderOptions()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    input_files = discover_video_inputs(input_path)
    clips = load_clips(input_files)
    if sum(c.duration for c in clips) <= 0:
        raise MediaError("Суммарная длительность клипов равна нулю")

    include_music = opts.music_path is not None
    if include_music and not Path(opts.music_path).exists():
        raise MediaError(f"Музыкальный файл не найден: {opts.music_path}")

    filter_complex, out_v, out_a = _build_filter_complex(clips, opts, include_music=include_music)

    cmd: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    for clip in clips:
        cmd += ["-i", str(clip.path)]
    if include_music:
        cmd += ["-i", str(opts.music_path)]

    cmd += [
        "-filter_complex",
        filter_complex,
        "-map",
        out_v,
        "-map",
        out_a,
        *choose_video_encoder(opts.use_nvenc, crf=opts.crf),
        "-c:a",
        "aac",
        "-b:a",
        opts.audio_bitrate,
        "-movflags",
        "+faststart",
        "-pix_fmt",
        "yuv420p",
        str(out),
    ]

    logger.info("Запуск базового рендера: %s клипов -> %s", len(clips), out)
    proc = run_command(cmd, timeout=600)
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-30:])
        raise RenderError(f"Ошибка рендера FFmpeg:\n{tail}")

    if not out.exists() or out.stat().st_size == 0:
        raise RenderError("Выходной файл не создан или пустой")

    out_info = probe_media(out)
    report = {
        "ok": True,
        "output": str(out.resolve()),
        "clips_count": len(clips),
        "game": opts.game,
        "style": opts.style,
        "seed": opts.seed,
        "settings": {
            "width": opts.target_width,
            "height": opts.target_height,
            "fps": opts.fps,
            "max_duration_seconds": opts.max_duration_seconds,
            "music": str(opts.music_path) if opts.music_path else None,
        },
        "result": out_info.summary(),
    }

    report_path = out.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Рендер завершён: %s", out)
    return report
