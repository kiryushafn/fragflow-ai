from __future__ import annotations

"""Универсальный анализ игрового клипа.

Использует комбинацию визуальных и аудиосигналов:
frame difference, optical flow, центральная область, вспышки,
RMS и onset-конверт звука. Это эвристика, а не распознавание
конкретных игровых событий (kill/headshot).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from fragflow.core.exceptions import AnalysisError, MediaError
from fragflow.engine.events import GameEvent
from fragflow.engine.media.audio import decode_audio_mono
from fragflow.engine.media.probe import probe_media


@dataclass(slots=True)
class AnalysisWeights:
    motion: float = 0.30
    center_motion: float = 0.18
    optical_flow: float = 0.12
    audio_rms: float = 0.15
    audio_onset: float = 0.15
    flash: float = 0.10

    def normalized(self) -> dict[str, float]:
        total = (
            self.motion
            + self.center_motion
            + self.optical_flow
            + self.audio_rms
            + self.audio_onset
            + self.flash
        )
        if total <= 0:
            return {
                "motion": 1 / 6,
                "center_motion": 1 / 6,
                "optical_flow": 1 / 6,
                "audio_rms": 1 / 6,
                "audio_onset": 1 / 6,
                "flash": 1 / 6,
            }
        return {
            "motion": self.motion / total,
            "center_motion": self.center_motion / total,
            "optical_flow": self.optical_flow / total,
            "audio_rms": self.audio_rms / total,
            "audio_onset": self.audio_onset / total,
            "flash": self.flash / total,
        }


@dataclass(slots=True)
class ClipAnalysis:
    clip_id: str
    path: Path
    duration: float
    fps: float
    width: int
    height: int
    has_audio: bool
    main_event: GameEvent | None
    events: list[GameEvent] = field(default_factory=list)
    recommended_in: float = 0.0
    recommended_out: float = 0.0
    slowdown_points: list[dict[str, Any]] = field(default_factory=list)
    motion_curve: list[dict[str, float]] = field(default_factory=list)
    audio_curve: list[dict[str, float]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "path": str(self.path),
            "duration": round(self.duration, 4),
            "fps": round(self.fps, 3),
            "width": self.width,
            "height": self.height,
            "has_audio": self.has_audio,
            "main_event": self.main_event.to_dict() if self.main_event else None,
            "events": [e.to_dict() for e in self.events],
            "recommended_in": round(self.recommended_in, 4),
            "recommended_out": round(self.recommended_out, 4),
            "slowdown_points": self.slowdown_points,
            "motion_curve": self.motion_curve,
            "audio_curve": self.audio_curve,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ClipAnalysis":
        events = [GameEvent.from_dict(e) for e in data.get("events", [])]
        main_data = data.get("main_event")
        main_event = GameEvent.from_dict(main_data) if main_data else None
        return cls(
            clip_id=str(data["clip_id"]),
            path=Path(str(data["path"])),
            duration=float(data.get("duration", 0.0)),
            fps=float(data.get("fps", 30.0)),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
            has_audio=bool(data.get("has_audio", False)),
            main_event=main_event,
            events=events,
            recommended_in=float(data.get("recommended_in", 0.0)),
            recommended_out=float(data.get("recommended_out", 0.0)),
            slowdown_points=list(data.get("slowdown_points") or []),
            motion_curve=list(data.get("motion_curve") or []),
            audio_curve=list(data.get("audio_curve") or []),
            metadata=dict(data.get("metadata") or {}),
        )


def _normalize(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return x.astype(np.float32)
    lo = float(np.percentile(x, 5))
    hi = float(np.percentile(x, 95))
    if hi - lo < 1e-9:
        return np.zeros_like(x, dtype=np.float32)
    return np.clip((x - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)


def _smooth(x: np.ndarray, width: int) -> np.ndarray:
    if width <= 1 or x.size == 0:
        return x
    kernel = np.ones(width, dtype=np.float32) / float(width)
    return np.convolve(x, kernel, mode="same").astype(np.float32)


def _pick_peaks(score: np.ndarray, times: np.ndarray, min_distance: float, threshold: float, max_peaks: int) -> list[int]:
    if score.size < 3:
        return [int(np.argmax(score))] if score.size else []
    candidates: list[int] = []
    for i in range(1, score.size - 1):
        if score[i] >= score[i - 1] and score[i] > score[i + 1] and score[i] >= threshold:
            candidates.append(i)
    candidates.sort(key=lambda i: float(score[i]), reverse=True)

    selected: list[int] = []
    for i in candidates:
        if all(abs(float(times[i]) - float(times[j])) >= min_distance for j in selected):
            selected.append(i)
        if len(selected) >= max_peaks:
            break
    if not selected:
        selected = [int(np.argmax(score))]
    selected.sort(key=lambda i: float(times[i]))
    return selected


def _audio_envelopes(audio: np.ndarray, sample_rate: int, hop: float = 0.05) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if audio.size == 0:
        z = np.zeros(1, dtype=np.float32)
        return z, z, z
    step = max(1, int(sample_rate * hop))
    n = max(1, int(np.ceil(audio.size / step)))
    rms = np.zeros(n, dtype=np.float32)
    for i in range(n):
        chunk = audio[i * step : (i + 1) * step]
        rms[i] = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2))) if chunk.size else 0.0
    onset = np.concatenate([[0.0], np.maximum(0.0, np.diff(rms))]).astype(np.float32)
    times = np.arange(n, dtype=np.float32) * hop
    return rms, onset, times


def _sample_envelope(times: np.ndarray, values: np.ndarray, t: float) -> float:
    if values.size == 0:
        return 0.0
    idx = int(np.argmin(np.abs(times - t)))
    return float(values[idx])


def _diff_position(diff: np.ndarray) -> dict[str, float]:
    h, w = diff.shape
    # Центральная область 80%
    y0, y1 = int(h * 0.1), int(h * 0.9)
    x0, x1 = int(w * 0.1), int(w * 0.9)
    region = diff[y0:y1, x0:x1].astype(np.float64)
    total = float(region.sum())
    if total <= 1e-6:
        return {"x": 0.5, "y": 0.5}
    ys, xs = np.nonzero(region > np.percentile(region, 85))
    if xs.size == 0:
        return {"x": 0.5, "y": 0.5}
    x = float(np.mean(xs) + x0) / max(1, w)
    y = float(np.mean(ys) + y0) / max(1, h)
    return {"x": float(np.clip(x, 0.0, 1.0)), "y": float(np.clip(y, 0.0, 1.0))}


def _collect_quick_features(
    path: Path,
    analysis_fps: float,
    max_width: int,
    weights: dict[str, float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise MediaError(f"OpenCV не может открыть видео: {path}")
    native_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = frame_count / native_fps if frame_count > 0 else 0.0
    if duration <= 0:
        cap.release()
        raise MediaError(f"Не удалось определить длительность клипа: {path}")

    times: list[float] = []
    brightness: list[float] = []
    contrast: list[float] = []
    motion: list[float] = []
    center_motion: list[float] = []
    flow: list[float] = []
    flash: list[float] = []
    positions: list[tuple[float, float]] = []

    prev_gray: np.ndarray | None = None
    prev_small: np.ndarray | None = None
    prev_brightness: float | None = None
    next_sample = 0.0
    idx = 0
    step = 1.0 / max(1.0, analysis_fps)

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0) / 1000.0
        if t <= 0.0:
            t = idx / native_fps
        idx += 1
        if t + 1e-6 < next_sample:
            continue
        next_sample = t + step

        h, w = frame.shape[:2]
        if w > max_width:
            scale = max_width / float(w)
            frame = cv2.resize(frame, (max_width, max(2, int(h * scale))), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
        small = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)

        b = float(np.mean(gray))
        c = float(np.std(gray))
        if prev_gray is not None:
            diff = np.abs(gray - prev_gray)
            m = float(np.mean(diff))
            gh, gw = gray.shape
            cd = diff[int(gh * 0.25) : int(gh * 0.75), int(gw * 0.25) : int(gw * 0.75)]
            cm = float(np.mean(cd)) if cd.size else 0.0
            pos = _diff_position(diff)
            if prev_small is not None:
                flow_arr = cv2.calcOpticalFlowFarneback(
                    prev_small, small, None, 0.5, 3, 15, 3, 5, 1.2, 0
                )
                fl = float(np.mean(np.linalg.norm(flow_arr, axis=2))) if flow_arr is not None else 0.0
            else:
                fl = 0.0
            fb = max(0.0, b - (prev_brightness if prev_brightness is not None else b))
            flash_v = fb * 3.0 + max(0.0, m - 0.12)
        else:
            m = cm = fl = flash_v = 0.0
            pos = {"x": 0.5, "y": 0.5}

        times.append(t)
        brightness.append(b)
        contrast.append(c)
        motion.append(m)
        center_motion.append(cm)
        flow.append(fl)
        flash.append(flash_v)
        positions.append((float(pos["x"]), float(pos["y"])))

        prev_gray = gray
        prev_small = small
        prev_brightness = b

    cap.release()
    if not times:
        raise AnalysisError(f"Не удалось прочитать кадры клипа: {path}")

    n = len(times)
    t_arr = np.asarray(times, dtype=np.float32)
    m_norm = _normalize(np.log1p(np.asarray(motion, dtype=np.float32)))
    cm_norm = _normalize(np.log1p(np.asarray(center_motion, dtype=np.float32)))
    flow_norm = _normalize(np.log1p(np.asarray(flow, dtype=np.float32)))
    flash_norm = _normalize(np.asarray(flash, dtype=np.float32))
    brightness_arr = np.asarray(brightness, dtype=np.float32)
    contrast_arr = np.asarray(contrast, dtype=np.float32)
    return t_arr, m_norm, cm_norm, flow_norm, flash_norm, brightness_arr, contrast_arr, np.asarray(positions, dtype=np.float32)


def _refine_peak(
    path: Path,
    peak_time: float,
    duration: float,
    audio_rms_norm: np.ndarray,
    audio_onset_norm: np.ndarray,
    audio_times: np.ndarray,
    weights: dict[str, float],
) -> tuple[float, dict[str, float]]:
    """Второй этап: покадровый анализ небольшого окна вокруг пика."""
    start = max(0.0, peak_time - 0.45)
    end = min(duration, peak_time + 0.45)
    if end <= start:
        return peak_time, {}

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return peak_time, {}
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000.0)

    times: list[float] = []
    motion: list[float] = []
    flash: list[float] = []
    prev: np.ndarray | None = None
    prev_b: float | None = None
    max_frames = 180

    while len(times) < max_frames:
        ok, frame = cap.read()
        if not ok:
            break
        t = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0) / 1000.0
        if t <= 0.0:
            t = start + len(times) / max(1.0, cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if t < start - 0.02:
            continue
        if t > end:
            break
        h, w = frame.shape[:2]
        if w > 320:
            frame = cv2.resize(frame, (320, max(2, int(h * 320 / w))), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
        b = float(np.mean(gray))
        if prev is not None:
            m = float(np.mean(np.abs(gray - prev)))
            fb = max(0.0, b - (prev_b if prev_b is not None else b))
            f = fb * 3.0 + max(0.0, m - 0.12)
        else:
            m = f = 0.0
        times.append(t)
        motion.append(m)
        flash.append(f)
        prev = gray
        prev_b = b

    cap.release()
    if not times:
        return peak_time, {}

    t_arr = np.asarray(times, dtype=np.float32)
    m_norm = _normalize(np.log1p(np.asarray(motion, dtype=np.float32)))
    f_norm = _normalize(np.asarray(flash, dtype=np.float32))
    a_rms = np.asarray([_sample_envelope(audio_times, audio_rms_norm, float(t)) for t in t_arr], dtype=np.float32)
    a_on = np.asarray([_sample_envelope(audio_times, audio_onset_norm, float(t)) for t in t_arr], dtype=np.float32)

    score = (
        weights["motion"] * m_norm
        + weights["flash"] * f_norm
        + weights["audio_rms"] * a_rms
        + weights["audio_onset"] * a_on
    )
    score = _smooth(score, 3)
    best = int(np.argmax(score))
    best_t = float(t_arr[best])
    # Не откатываемся далеко от исходного пика
    if abs(best_t - peak_time) > 0.6:
        return peak_time, {}
    signals = {
        "motion": float(m_norm[best]),
        "flash": float(f_norm[best]),
        "audio_rms": float(a_rms[best]),
        "audio_onset": float(a_on[best]),
        "score": float(score[best]),
    }
    return best_t, signals


def analyze_clip(
    path: str | Path,
    clip_id: str | None = None,
    analysis_fps: float = 12.0,
    max_analysis_width: int = 240,
    weights: AnalysisWeights | None = None,
    max_events: int = 6,
) -> ClipAnalysis:
    """Анализирует клип и возвращает главный момент + дополнительные пики."""
    p = Path(path).resolve()
    if not p.exists():
        raise MediaError(f"Клип не найден: {p}")
    info = probe_media(p)
    if not info.has_video:
        raise MediaError(f"В клипе нет видеопотока: {p}")

    w = AnalysisWeights() if weights is None else weights
    w_norm = w.normalized()

    t_arr, m_norm, cm_norm, flow_norm, flash_norm, brightness, contrast, positions = _collect_quick_features(
        p, analysis_fps=analysis_fps, max_width=max_analysis_width, weights=w_norm
    )
    duration = float(info.duration or (float(t_arr[-1]) if t_arr.size else 0.0))

    has_audio = info.has_audio
    if has_audio:
        audio = decode_audio_mono(p, sample_rate=16000)
        if audio.size == 0:
            has_audio = False
            a_rms_raw = np.zeros(1, dtype=np.float32)
            a_on_raw = np.zeros(1, dtype=np.float32)
            a_times = np.zeros(1, dtype=np.float32)
        else:
            a_rms_raw, a_on_raw, a_times = _audio_envelopes(audio, 16000, hop=0.05)
    else:
        a_rms_raw = np.zeros(1, dtype=np.float32)
        a_on_raw = np.zeros(1, dtype=np.float32)
        a_times = np.zeros(1, dtype=np.float32)

    a_rms = _normalize(np.log1p(a_rms_raw))
    a_on = _normalize(a_on_raw)
    rms_at_frames = np.asarray([_sample_envelope(a_times, a_rms, float(t)) for t in t_arr], dtype=np.float32)
    onset_at_frames = np.asarray([_sample_envelope(a_times, a_on, float(t)) for t in t_arr], dtype=np.float32)

    score = (
        w_norm["motion"] * m_norm
        + w_norm["center_motion"] * cm_norm
        + w_norm["optical_flow"] * flow_norm
        + w_norm["flash"] * flash_norm
        + w_norm["audio_rms"] * rms_at_frames
        + w_norm["audio_onset"] * onset_at_frames
    )
    score = _smooth(score, 3)

    peak_indices = _pick_peaks(score, t_arr, min_distance=0.55, threshold=0.30, max_peaks=max_events)

    # Второй этап: уточняем топ-3 пика
    refined: dict[int, tuple[float, dict[str, float]]] = {}
    for i in sorted(peak_indices, key=lambda k: float(score[k]), reverse=True)[:3]:
        refined[i] = _refine_peak(
            p,
            float(t_arr[i]),
            duration,
            a_rms,
            a_on,
            a_times,
            w_norm,
        )

    events: list[GameEvent] = []
    for order, i in enumerate(peak_indices):
        quick_t = float(t_arr[i])
        quick_score = float(score[i])
        t_ref, sig = refined.get(i, (quick_t, {}))
        # Если второй этап дал более сильный пик — используем его
        if sig and sig.get("score", 0.0) >= quick_score * 0.9:
            t_event = t_ref
            event_score = max(quick_score, float(sig.get("score", quick_score)))
        else:
            t_event = quick_t
            event_score = quick_score

        # Позиция: берём из ближайшего быстрого сэмпла
        pos_idx = int(np.argmin(np.abs(t_arr - t_event)))
        pos = {"x": float(positions[pos_idx, 0]), "y": float(positions[pos_idx, 1])}

        audio_strength = max(
            _sample_envelope(a_times, a_rms, t_event),
            _sample_envelope(a_times, a_on, t_event),
        )
        visual_strength = max(
            _sample_envelope(t_arr, m_norm, t_event),
            _sample_envelope(t_arr, flash_norm, t_event),
        )
        if event_score >= 0.42 and (audio_strength >= 0.25 or visual_strength >= 0.45):
            event_type = "action_peak"
        elif visual_strength >= 0.35:
            event_type = "movement_peak"
        else:
            event_type = "unknown"

        # Prominence: насколько пик выше локального фона
        lo = max(0, i - 3)
        hi = min(score.size, i + 4)
        background = float(np.median(score[lo:hi])) if hi > lo else 0.0
        prominence = float(np.clip(event_score - background, 0.0, 1.0))
        confidence = float(np.clip(0.35 + 0.45 * event_score + 0.15 * prominence, 0.0, 0.95))

        events.append(
            GameEvent(
                id=f"event_{order + 1:03d}",
                clip_id=clip_id or p.stem,
                timestamp=t_event,
                event_type=event_type,  # type: ignore[arg-type]
                confidence=confidence,
                intensity=float(np.clip(event_score, 0.0, 1.0)),
                position=pos,
                metadata={
                    "detector": "universal_heuristic",
                    "stage": "quick+refined" if i in refined else "quick",
                    "signals": {
                        "motion": round(float(_sample_envelope(t_arr, m_norm, t_event)), 4),
                        "center_motion": round(float(_sample_envelope(t_arr, cm_norm, t_event)), 4),
                        "optical_flow": round(float(_sample_envelope(t_arr, flow_norm, t_event)), 4),
                        "flash": round(float(_sample_envelope(t_arr, flash_norm, t_event)), 4),
                        "audio_rms": round(float(_sample_envelope(a_times, a_rms, t_event)), 4),
                        "audio_onset": round(float(_sample_envelope(a_times, a_on, t_event)), 4),
                    },
                    "note": "Универсальная эвристика. Не является точным распознаванием kill/headshot.",
                },
            )
        )

    if events:
        main_event = max(events, key=lambda e: e.intensity * e.confidence)
    else:
        main_event = GameEvent(
            id="event_001",
            clip_id=clip_id or p.stem,
            timestamp=duration * 0.5,
            event_type="unknown",
            confidence=0.2,
            intensity=0.2,
            metadata={"detector": "fallback", "note": "Пики не найдены, используется середина клипа."},
        )
        events = [main_event]

    pre_roll = 1.4
    post_roll = 2.2
    rec_in = max(0.0, main_event.timestamp - pre_roll)
    rec_out = min(duration, main_event.timestamp + post_roll)
    if rec_out - rec_in < min(2.0, duration):
        rec_in = max(0.0, min(rec_in, duration - min(2.0, duration)))
        rec_out = min(duration, rec_in + min(2.0, duration))

    step = max(1, int(round(0.1 * analysis_fps)))
    motion_curve = [
        {"time": round(float(t_arr[i]), 3), "value": round(float(score[i]), 4)}
        for i in range(0, t_arr.size, step)
    ]
    audio_curve = [
        {"time": round(float(a_times[i]), 3), "value": round(float(a_rms[i]), 4)}
        for i in range(0, a_times.size, max(1, int(round(0.1 / 0.05))))
    ]

    return ClipAnalysis(
        clip_id=clip_id or p.stem,
        path=p,
        duration=duration,
        fps=float(info.fps or 30.0),
        width=int(info.width or 0),
        height=int(info.height or 0),
        has_audio=has_audio,
        main_event=main_event,
        events=events,
        recommended_in=rec_in,
        recommended_out=rec_out,
        slowdown_points=[
            {"time": round(max(0.0, main_event.timestamp - 0.30), 4), "type": "pre_impact"},
            {"time": round(main_event.timestamp, 4), "type": "impact"},
        ],
        motion_curve=motion_curve,
        audio_curve=audio_curve,
        metadata={
            "analysis_fps": analysis_fps,
            "max_analysis_width": max_analysis_width,
            "weights": {k: round(v, 4) for k, v in w_norm.items()},
            "quick_samples": int(t_arr.size),
            "has_audio": has_audio,
        },
    )
