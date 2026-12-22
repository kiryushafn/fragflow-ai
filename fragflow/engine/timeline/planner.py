from __future__ import annotations

import random
from typing import Any, Literal

import numpy as np

from fragflow.core.exceptions import TimelineError
from fragflow.engine.analysis import ClipAnalysis
from fragflow.engine.events import GameEvent
from fragflow.engine.music import MusicMap, choose_music_window

from .models import Timeline, TimelineSegment, validate_timeline

OrderMode = Literal["auto", "preserve"]


def _event_score(event: GameEvent) -> float:
    return float(event.intensity * 0.6 + event.confidence * 0.4)


def _candidate_events(
    analyses: list[ClipAnalysis],
    order_mode: OrderMode,
    seed: int,
    required_clip_ids: set[str] | None,
) -> list[tuple[GameEvent, ClipAnalysis]]:
    """Формирует кандидатов: сначала по одному событию на клип, затем остальные."""
    required_clip_ids = required_clip_ids or set()
    rng = random.Random(seed)

    primary: list[tuple[GameEvent, ClipAnalysis, int]] = []
    extras: list[tuple[GameEvent, ClipAnalysis, int]] = []

    for clip_index, analysis in enumerate(analyses):
        usable = [
            e
            for e in analysis.events
            if 0.25 <= e.timestamp <= max(0.25, analysis.duration - 0.25)
        ]
        if not usable:
            usable = list(analysis.events)
        if not usable:
            continue
        usable.sort(key=_event_score, reverse=True)
        primary.append((usable[0], analysis, clip_index))
        for e in usable[1:]:
            extras.append((e, analysis, clip_index))

    if order_mode == "preserve":
        primary.sort(key=lambda x: x[2])
        extras.sort(key=lambda x: (x[2], x[0].timestamp))
    else:
        def jittered(item: tuple[GameEvent, ClipAnalysis, int]) -> float:
            return _event_score(item[0]) + rng.uniform(-0.06, 0.06)

        primary.sort(key=jittered, reverse=True)
        extras.sort(key=jittered, reverse=True)

    # Обязательные клипы — в начало
    primary.sort(key=lambda x: 0 if x[1].clip_id in required_clip_ids else 1)

    ordered = primary + extras
    return [(e, a) for e, a, _ in ordered]


def _nearest_beat(
    music: MusicMap,
    abs_time: float,
    tolerance: float = 0.30,
) -> float | None:
    best: tuple[float, float] | None = None
    for beat in music.beats:
        diff = abs(beat.time - abs_time)
        if diff > tolerance:
            continue
        bonus = 0.04 if beat.type in {"impact", "drop"} else 0.02 if beat.type == "strong" else 0.0
        score = -diff + bonus + 0.02 * beat.strength
        if best is None or score > best[0]:
            best = (score, beat.time)
    return best[1] if best else None


def plan_timeline(
    analyses: list[ClipAnalysis],
    music: MusicMap | None,
    target_duration: float = 30.0,
    style: str = "clean",
    seed: int = 42,
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
    game: str = "generic",
    order_mode: OrderMode = "auto",
    required_clip_ids: set[str] | None = None,
    min_segment: float = 0.8,
    max_segment: float = 4.0,
) -> Timeline:
    """Строит музыкально-синхронизированный таймлайн (Phase 2).

    Используется жадный выбор событий + привязка к ближайшему биту.
    Кривые скорости/эффекты появятся в следующих фазах.
    """
    if not analyses:
        raise TimelineError("Нет проанализированных клипов")
    if target_duration <= 0:
        raise TimelineError("Целевая длительность должна быть положительной")
    if target_duration > 90.0:
        raise TimelineError("Максимальная длительность ролика — 90 секунд")

    candidates = _candidate_events(analyses, order_mode, seed, required_clip_ids)
    if not candidates:
        raise TimelineError("Не найдено ни одного события для монтажа")

    warnings: list[str] = []
    requested_duration = float(target_duration)
    music_window: dict[str, Any] | None = None
    window_start = 0.0

    if music is not None:
        music_window = choose_music_window(music, target_duration)
        music.selected_window = music_window
        window_start = float(music_window["start"])
        window_end = float(music_window["end"])
        duration = min(target_duration, max(0.0, window_end - window_start))
        if duration < target_duration - 1e-6:
            warnings.append(
                f"Музыка короче запрошенной длительности: {duration:.2f} c вместо {target_duration:.2f} c"
            )
    else:
        duration = min(target_duration, sum(a.duration for a in analyses))
        warnings.append("Музыка не передана: используется фиксированная сетка склеек без beat-sync.")

    if duration < min_segment:
        raise TimelineError("Недостаточно длительности для монтажа")

    # Число сегментов: ограничено событиями, минимальной длиной и доступной длительностью
    n = min(len(candidates), max(1, int(np.floor(duration / min_segment))))
    if n <= 0:
        raise TimelineError("Не удалось выбрать ни одного сегмента")

    # Если сегменты получаются слишком длинными — сокращаем итоговую длительность
    if duration / n > max_segment:
        duration = n * max_segment
        warnings.append(f"Длительность сокращена до {duration:.2f} c из-за лимита длины сегмента")

    # Подбираем n так, чтобы сегмент помещался в самый короткий выбранный клип
    while n > 1:
        selected_analyses = [a for _, a in candidates[:n]]
        min_clip_duration = min(a.duration for a in selected_analyses)
        if duration / n <= min_clip_duration + 1e-6:
            break
        n -= 1
    selected = candidates[:n]
    if not selected:
        raise TimelineError("Не удалось выбрать сегменты для таймлайна")

    min_clip_duration = min(a.duration for _, a in selected)
    if duration / n > min_clip_duration + 1e-6:
        duration = n * min_clip_duration
        warnings.append(f"Длительность сокращена до {duration:.2f} c из-за короткого клипа")
    if duration < min_segment:
        raise TimelineError("Клипы слишком короткие для выбранного монтажа")

    seg_len = duration / n
    boundaries = [i * seg_len for i in range(n + 1)]
    boundaries[-1] = duration

    rng = random.Random(seed)
    targets: list[float] = []
    for i in range(n):
        lo = boundaries[i] + 0.12 * seg_len
        hi = boundaries[i + 1] - 0.12 * seg_len
        desired = boundaries[i] + (0.5 + rng.uniform(-0.12, 0.12)) * seg_len
        desired = float(np.clip(desired, lo, hi))
        target = desired
        if music is not None:
            snapped = _nearest_beat(music, window_start + desired, tolerance=min(0.30, 0.30 * seg_len))
            if snapped is not None:
                rel = snapped - window_start
                if lo - 1e-6 <= rel <= hi + 1e-6:
                    target = float(rel)
        targets.append(float(np.clip(target, lo, hi)))

    segments: list[TimelineSegment] = []
    max_sync_error = 0.0
    used_clip_ids: set[str] = set()

    for i, (event, analysis) in enumerate(selected):
        timeline_in = boundaries[i]
        timeline_out = boundaries[i + 1]
        seg_duration = timeline_out - timeline_in
        target_beat = targets[i]
        event_offset = float(np.clip(target_beat - timeline_in, 0.05, seg_duration - 0.05))

        source_in = event.timestamp - event_offset
        source_out = source_in + seg_duration
        if source_in < 0.0:
            source_in = 0.0
            source_out = min(analysis.duration, seg_duration)
        if source_out > analysis.duration:
            source_out = analysis.duration
            source_in = max(0.0, source_out - seg_duration)

        actual_event_offset = event.timestamp - source_in
        sync_error = abs(actual_event_offset - event_offset)
        max_sync_error = max(max_sync_error, sync_error)
        used_clip_ids.add(analysis.clip_id)

        segments.append(
            TimelineSegment(
                clip_id=analysis.clip_id,
                clip_path=str(analysis.path),
                source_in=float(source_in),
                source_out=float(source_out),
                timeline_in=float(timeline_in),
                timeline_out=float(timeline_out),
                source_event=float(event.timestamp),
                target_beat=float(target_beat),
                speed_curve=[],
                effects=[],
                transition={"type": "cut"},
                metadata={
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "event_confidence": round(event.confidence, 4),
                    "event_intensity": round(event.intensity, 4),
                    "event_score": round(_event_score(event), 4),
                    "sync_error_seconds": round(sync_error, 4),
                    "beat_synced": music is not None,
                    "order_index": i,
                },
            )
        )

    if len(selected) < len(candidates):
        unused = {a.clip_id for _, a in candidates[len(selected):]} - used_clip_ids
        if unused:
            warnings.append(
                "Использованы не все клипы/события. Увеличьте длительность или выберите меньше клипов: "
                + ", ".join(sorted(unused))
            )

    music_info: dict[str, Any] | None = None
    if music is not None and music_window is not None:
        music_info = {
            "path": str(music.path),
            "start": round(window_start, 4),
            "end": round(window_start + duration, 4),
            "bpm": round(music.bpm, 2),
            "section": music_window.get("type"),
        }

    timeline = Timeline(
        version=1,
        duration=round(duration, 6),
        fps=fps,
        style=style,
        seed=seed,
        game=game,
        width=width,
        height=height,
        segments=segments,
        music=music_info,
        tracks={
            "video": [{"segments": len(segments)}],
            "music": [] if music_info is None else [music_info],
            "game_audio": [{"segment": i, "volume": 0.35} for i in range(len(segments))],
            "sfx": [],
            "overlays": [],
        },
        metadata={
            "requested_duration": round(requested_duration, 4),
            "effective_duration": round(duration, 4),
            "clips_used": len(used_clip_ids),
            "segments": len(segments),
            "order_mode": order_mode,
            "planner": "greedy_events+beat_snap",
            "max_sync_error_seconds": round(max_sync_error, 4),
            "warnings": warnings,
        },
    )

    errors = validate_timeline(timeline)
    if errors:
        raise TimelineError("Некорректный таймлайн: " + "; ".join(errors))
    return timeline
