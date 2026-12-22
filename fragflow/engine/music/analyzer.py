from __future__ import annotations

"""Анализ музыкальной композиции без тяжёлых ML-зависимостей.

Реализован на NumPy: STFT, spectral flux, RMS, low-band energy,
автокорреляция для BPM, сетка битов, эвристическая структура трека.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from fragflow.core.exceptions import AnalysisError
from fragflow.engine.media.audio import decode_audio_mono

BeatType = Literal["minor", "normal", "strong", "impact", "drop"]
SectionType = Literal["intro", "build", "drop", "breakdown", "groove", "outro"]


@dataclass(slots=True)
class Beat:
    time: float
    strength: float
    type: BeatType

    def to_dict(self) -> dict[str, Any]:
        return {"time": round(self.time, 4), "strength": round(self.strength, 4), "type": self.type}


@dataclass(slots=True)
class MusicSection:
    start: float
    end: float
    type: SectionType
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": round(self.start, 4),
            "end": round(self.end, 4),
            "type": self.type,
            "confidence": round(self.confidence, 4),
        }


@dataclass(slots=True)
class MusicMap:
    path: Path
    bpm: float
    bpm_confidence: float
    duration: float
    beats: list[Beat] = field(default_factory=list)
    downbeats: list[dict[str, float]] = field(default_factory=list)
    onsets: list[dict[str, float]] = field(default_factory=list)
    sections: list[MusicSection] = field(default_factory=list)
    energy_curve: list[dict[str, float]] = field(default_factory=list)
    selected_window: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "bpm": round(self.bpm, 2),
            "bpm_confidence": round(self.bpm_confidence, 4),
            "duration": round(self.duration, 4),
            "beats": [b.to_dict() for b in self.beats],
            "downbeats": self.downbeats,
            "onsets": self.onsets,
            "sections": [s.to_dict() for s in self.sections],
            "energy_curve": self.energy_curve,
            "selected_window": self.selected_window,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MusicMap":
        beats = [
            Beat(time=float(b["time"]), strength=float(b.get("strength", 0.0)), type=b.get("type", "normal"))
            for b in data.get("beats", [])
        ]
        sections = [
            MusicSection(
                start=float(s["start"]),
                end=float(s["end"]),
                type=s.get("type", "groove"),
                confidence=float(s.get("confidence", 0.5)),
            )
            for s in data.get("sections", [])
        ]
        return cls(
            path=Path(str(data["path"])),
            bpm=float(data.get("bpm", 120.0)),
            bpm_confidence=float(data.get("bpm_confidence", 0.0)),
            duration=float(data.get("duration", 0.0)),
            beats=beats,
            downbeats=list(data.get("downbeats") or []),
            onsets=list(data.get("onsets") or []),
            sections=sections,
            energy_curve=list(data.get("energy_curve") or []),
            selected_window=data.get("selected_window"),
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


def _stft_magnitude(y: np.ndarray, n_fft: int, hop: int) -> tuple[np.ndarray, np.ndarray]:
    if y.size < n_fft:
        y = np.pad(y, (0, n_fft - y.size))
    window = np.hanning(n_fft).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop]
    spec = np.abs(np.fft.rfft(frames * window, axis=1)).astype(np.float32)
    return spec, frames


def _estimate_bpm(onset_env: np.ndarray, frame_rate: float) -> tuple[float, float]:
    x = onset_env.astype(np.float64) - float(np.mean(onset_env))
    if x.size < 16 or float(np.max(np.abs(x))) < 1e-9:
        return 120.0, 0.0

    n = x.size
    fft_size = 1 << int(np.ceil(np.log2(2 * n)))
    spectrum = np.fft.rfft(x, n=fft_size)
    autocorr = np.fft.irfft(np.abs(spectrum) ** 2, n=fft_size)[:n]
    if autocorr[0] <= 0:
        return 120.0, 0.0

    lag_min = max(1, int(round(frame_rate * 60.0 / 200.0)))
    lag_max = min(n - 2, int(round(frame_rate * 60.0 / 60.0)))
    if lag_max <= lag_min:
        return 120.0, 0.0

    segment = autocorr[lag_min : lag_max + 1]
    best_offset = int(np.argmax(segment))
    lag = lag_min + best_offset
    # Параболическая интерполяция вокруг пика
    if 0 < lag < n - 1:
        a, b, c = autocorr[lag - 1], autocorr[lag], autocorr[lag + 1]
        denom = a - 2 * b + c
        if abs(denom) > 1e-12:
            lag = lag + 0.5 * (a - c) / denom
    lag = max(1.0, lag)
    bpm = 60.0 * frame_rate / lag
    # Нормализация диапазона
    while bpm < 60.0:
        bpm *= 2.0
    while bpm > 200.0:
        bpm /= 2.0
    confidence = float(np.clip(autocorr[int(round(lag))] / (autocorr[0] + 1e-9) * 4.0, 0.0, 1.0))
    return float(bpm), confidence


def _pick_peaks(env: np.ndarray, times: np.ndarray, min_distance: float, threshold: float) -> list[tuple[float, float]]:
    if env.size < 3:
        return []
    peaks: list[tuple[float, float]] = []
    min_gap = min_distance
    for i in range(1, env.size - 1):
        if env[i] >= env[i - 1] and env[i] > env[i + 1] and env[i] >= threshold:
            t = float(times[i])
            strength = float(env[i])
            if peaks and t - peaks[-1][0] < min_gap:
                if strength > peaks[-1][1]:
                    peaks[-1] = (t, strength)
                continue
            peaks.append((t, strength))
    return peaks


def _sample_envelope(env: np.ndarray, frame_rate: float, t: float, radius: float = 0.05) -> float:
    center = int(round(t * frame_rate))
    r = max(1, int(round(radius * frame_rate)))
    lo = max(0, center - r)
    hi = min(env.size, center + r + 1)
    if hi <= lo:
        return 0.0
    return float(np.max(env[lo:hi]))


def _beat_grid(onset_env: np.ndarray, frame_rate: float, bpm: float, duration: float) -> list[float]:
    period = 60.0 / max(1.0, bpm)
    if period <= 0:
        return []
    # Поиск фазы: максимизируем среднюю силу onset-конверта на сетке
    phases = np.linspace(0.0, period, 96, endpoint=False)
    best_phase = 0.0
    best_score = -1.0
    for phase in phases:
        times = np.arange(phase, duration, period)
        if times.size == 0:
            continue
        score = float(np.mean([_sample_envelope(onset_env, frame_rate, float(t)) for t in times]))
        if score > best_score:
            best_score = score
            best_phase = float(phase)
    return [float(t) for t in np.arange(best_phase, duration, period)]


def _build_sections(duration: float, rms: np.ndarray, frame_times: np.ndarray) -> list[MusicSection]:
    if duration <= 0 or rms.size == 0:
        return []
    # Усредняем энергию по окнам ~1 сек
    window = 1.0
    starts = np.arange(0.0, duration, window)
    energies: list[float] = []
    for s in starts:
        mask = (frame_times >= s) & (frame_times < s + window)
        energies.append(float(np.mean(rms[mask])) if np.any(mask) else 0.0)
    energies_arr = _normalize(np.asarray(energies, dtype=np.float32))
    energies_arr = _smooth(energies_arr, 3)

    labels: list[SectionType] = []
    for i, e in enumerate(energies_arr):
        pos = (i + 0.5) / max(1, len(energies_arr))
        if pos < 0.12 and e < 0.75:
            labels.append("intro")
        elif pos > 0.88:
            labels.append("outro")
        elif e < 0.33:
            labels.append("breakdown")
        elif e > 0.62:
            labels.append("drop")
        else:
            labels.append("groove")

    # Простейшее определение build: рост энергии перед drop
    for i in range(1, len(labels)):
        if labels[i] == "drop" and labels[i - 1] in {"groove", "breakdown"}:
            # последняя секунда перед drop помечается как build
            labels[i - 1] = "build"

    sections: list[MusicSection] = []
    run_start = 0
    for i in range(1, len(labels) + 1):
        if i == len(labels) or labels[i] != labels[run_start]:
            start = float(starts[run_start])
            end = float(min(duration, starts[i] if i < len(starts) else duration))
            if end - start >= 0.5:
                e = float(np.mean(energies_arr[run_start:i]))
                confidence = float(np.clip(0.55 + 0.4 * abs(e - 0.5), 0.5, 0.95))
                sections.append(MusicSection(start=start, end=end, type=labels[run_start], confidence=confidence))
            run_start = i

    if not sections:
        return [MusicSection(0.0, duration, "groove", 0.5)]
    sections[0].start = 0.0
    sections[-1].end = duration
    return sections


def _classify_beat(strength: float, section_type: str) -> BeatType:
    if strength < 0.30:
        return "minor"
    if strength < 0.55:
        return "normal"
    if strength < 0.75:
        return "strong"
    if strength >= 0.92 and section_type == "drop":
        return "drop"
    return "impact"


def _section_at(sections: list[MusicSection], t: float) -> str:
    for s in sections:
        if s.start <= t < s.end:
            return s.type
    return "groove"


def choose_music_window(music: MusicMap, target_duration: float) -> dict[str, Any]:
    """Выбирает лучший непрерывный отрезок трека под целевую длительность."""
    duration = music.duration
    target = min(float(target_duration), duration)
    if target <= 0:
        return {"start": 0.0, "end": 0.0, "type": "groove", "confidence": 0.0, "score": 0.0}

    # Кумулятивная энергия по кадрам (для быстрой оценки окна)
    if music.energy_curve:
        et = np.asarray([p["time"] for p in music.energy_curve], dtype=np.float64)
        ev = np.asarray([p["value"] for p in music.energy_curve], dtype=np.float64)
    else:
        et = np.asarray([0.0, duration], dtype=np.float64)
        ev = np.asarray([0.5, 0.5], dtype=np.float64)

    candidates = [b.time for b in music.beats if b.time + target <= duration + 1e-6]
    if not candidates:
        candidates = [0.0]
    # Добавляем старты секций
    candidates.extend([s.start for s in music.sections if s.start + target <= duration + 1e-6])
    candidates = sorted(set(round(c, 4) for c in candidates))

    best_start = 0.0
    best_score = -1.0
    for start in candidates:
        end = start + target
        mask = (et >= start) & (et < end)
        mean_energy = float(np.mean(ev[mask])) if np.any(mask) else 0.0
        # Бонус за старт рядом с drop-секцией
        bonus = 0.0
        for s in music.sections:
            if s.type == "drop" and abs(s.start - start) <= 0.35:
                bonus = 0.25 * s.confidence
                break
        # Штраф за слишком раннее/позднее начало
        edge_penalty = 0.05 if start < 1.0 else 0.0
        score = mean_energy + bonus - edge_penalty
        if score > best_score:
            best_score = score
            best_start = start

    # Выравнивание старта на ближайший бит
    if music.beats:
        nearest = min(music.beats, key=lambda b: abs(b.time - best_start))
        if abs(nearest.time - best_start) <= 0.25 and nearest.time + target <= duration + 1e-6:
            best_start = nearest.time
    end = min(duration, best_start + target)
    sec_type = _section_at(music.sections, best_start)
    sec_conf = 0.5
    for s in music.sections:
        if s.start <= best_start < s.end:
            sec_conf = s.confidence
            break
    return {
        "start": round(best_start, 4),
        "end": round(end, 4),
        "type": sec_type,
        "confidence": round(sec_conf, 4),
        "score": round(float(best_score), 4),
    }


def analyze_music(path: str | Path, target_duration: float | None = None) -> MusicMap:
    p = Path(path)
    sample_rate = 22050
    y = decode_audio_mono(p, sample_rate=sample_rate)
    if y.size == 0:
        raise AnalysisError(f"В файле нет аудиодорожки: {p}")
    duration = float(y.size) / sample_rate
    if duration < 0.5:
        raise AnalysisError("Аудиофайл слишком короткий для анализа")

    n_fft = 2048
    hop = 512
    spec, frames = _stft_magnitude(y, n_fft=n_fft, hop=hop)
    frame_rate = sample_rate / hop
    frame_times = (np.arange(spec.shape[0]) * hop + n_fft / 2.0) / sample_rate

    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1)).astype(np.float32)
    flux = np.sum(np.maximum(0.0, np.diff(spec, axis=0)), axis=1).astype(np.float32)
    flux = np.concatenate([[0.0], flux])

    bin_hz = sample_rate / n_fft
    low_bins = max(1, int(200.0 / bin_hz))
    low = np.sum(spec[:, :low_bins], axis=1).astype(np.float32)
    low_flux = np.concatenate([[0.0], np.maximum(0.0, np.diff(low))]).astype(np.float32)

    onset_env = 0.7 * _normalize(flux) + 0.3 * _normalize(low_flux)
    onset_env = _smooth(onset_env, 3)
    rms_norm = _normalize(_smooth(rms, 5))

    bpm, bpm_conf = _estimate_bpm(onset_env, frame_rate)
    onset_peaks = _pick_peaks(onset_env, frame_times, min_distance=0.08, threshold=0.18)
    if bpm_conf < 0.12 and len(onset_peaks) >= 4:
        # Резервный режим: BPM ненадёжен, используем сами onset-события как сетку акцентов
        beat_times = [float(t) for t, _ in onset_peaks]
    else:
        beat_times = _beat_grid(onset_env, frame_rate, bpm, duration)
    sections = _build_sections(duration, rms_norm, frame_times)

    # Нормировка силы бита по 95-му перцентилю onset-конверта
    peak_scale = float(np.percentile(onset_env, 95)) if onset_env.size else 1.0
    peak_scale = max(peak_scale, 1e-6)

    beats: list[Beat] = []
    for t in beat_times:
        strength = _sample_envelope(onset_env, frame_rate, t) / peak_scale
        strength = float(np.clip(strength, 0.0, 1.0))
        sec = _section_at(sections, t)
        beats.append(Beat(time=float(t), strength=strength, type=_classify_beat(strength, sec)))

    downbeats: list[dict[str, float]] = []
    if beats:
        best_phase = max(
            range(4),
            key=lambda phase: float(np.mean([b.strength for b in beats[phase::4]])) if beats[phase::4] else -1.0,
        )
        for b in beats[best_phase::4]:
            downbeats.append({"time": round(b.time, 4), "strength": round(b.strength, 4)})

    onsets = [
        {"time": round(t, 4), "strength": round(s, 4)}
        for t, s in onset_peaks
    ]

    # Разреженная кривая энергии для отчётов/графиков
    step = max(1, int(round(0.1 * frame_rate)))
    energy_curve = [
        {"time": round(float(frame_times[i]), 3), "value": round(float(rms_norm[i]), 4)}
        for i in range(0, rms_norm.size, step)
    ]

    music = MusicMap(
        path=p.resolve(),
        bpm=bpm,
        bpm_confidence=bpm_conf,
        duration=duration,
        beats=beats,
        downbeats=downbeats,
        onsets=onsets,
        sections=sections,
        energy_curve=energy_curve,
    )
    if target_duration is not None:
        music.selected_window = choose_music_window(music, target_duration)
    return music
