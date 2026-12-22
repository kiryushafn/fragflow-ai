from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any

WIDTH = 1200
PANEL_HEIGHT = 180
MARGIN = 60


def _polyline(points: list[tuple[float, float]], color: str, width: float = 1.5, opacity: float = 1.0) -> str:
    if len(points) < 2:
        return ""
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    return f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{width}" opacity="{opacity}" />'


def _map_curve(
    curve: list[dict[str, Any]],
    t0: float,
    t1: float,
    x0: float,
    panel_y: float,
    panel_h: float,
    max_time: float,
    max_value: float = 1.0,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    span = max(1e-6, t1 - t0)
    for p in curve:
        t = float(p.get("time", 0.0))
        if t < t0 - 1e-6 or t > t1 + 1e-6:
            continue
        v = max(0.0, min(max_value, float(p.get("value", 0.0))))
        x = MARGIN + (t / max(1e-6, max_time)) * (WIDTH - 2 * MARGIN)
        y = panel_y + panel_h - (v / max(1e-6, max_value)) * panel_h
        pts.append((x, y))
    return pts


def generate_debug_svg(
    video_analysis: list[dict[str, Any]],
    music_analysis: dict[str, Any] | None,
    timeline: dict[str, Any],
    output_path: str | Path,
) -> Path:
    """Создаёт SVG-диаграмму: музыка, движение, события, сегменты таймлайна."""
    duration = float(timeline.get("duration", 0.0))
    if duration <= 0:
        duration = 1.0
    plot_w = WIDTH - 2 * MARGIN
    total_h = MARGIN * 2 + PANEL_HEIGHT * 4 + 60

    def tx(t: float) -> float:
        return MARGIN + (max(0.0, min(duration, t)) / duration) * plot_w

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{total_h}" viewBox="0 0 {WIDTH} {total_h}">',
        '<rect width="100%" height="100%" fill="#0f1218" />',
        f'<text x="{MARGIN}" y="30" fill="#e8edf5" font-family="Segoe UI, Arial" font-size="20" font-weight="700">FRAGFLOW debug timeline</text>',
        f'<text x="{MARGIN}" y="50" fill="#8b98ab" font-family="Segoe UI, Arial" font-size="12">duration={duration:.2f}s | style={escape(str(timeline.get("style", "")))} | seed={timeline.get("seed")}</text>',
    ]

    # Панель 1: музыка
    y1 = MARGIN + 50
    parts.append(f'<rect x="{MARGIN}" y="{y1}" width="{plot_w}" height="{PANEL_HEIGHT}" fill="#151a23" stroke="#2a3342" />')
    parts.append(f'<text x="{MARGIN + 8}" y="{y1 + 18}" fill="#9fb0c8" font-family="Segoe UI, Arial" font-size="12">Музыка: энергия / биты</text>')
    if music_analysis:
        energy = music_analysis.get("energy_curve") or []
        pts = _map_curve(energy, 0.0, duration, MARGIN, y1 + 10, PANEL_HEIGHT - 20, duration)
        parts.append(_polyline(pts, "#4cc9f0", 2.0))
        for beat in music_analysis.get("beats", []):
            t = float(beat.get("time", 0.0))
            if 0 <= t <= duration:
                x = tx(t)
                color = "#f72585" if beat.get("type") in {"impact", "drop"} else "#5c6b82"
                parts.append(f'<line x1="{x:.1f}" y1="{y1 + 10}" x2="{x:.1f}" y2="{y1 + PANEL_HEIGHT - 10}" stroke="{color}" stroke-width="1" opacity="0.45" />')
        window = music_analysis.get("selected_window") or {}
        if window:
            ws = float(window.get("start", 0.0))
            we = float(window.get("end", 0.0))
            # Окно показано в координатах трека, а не таймлайна — отметим подписью
            parts.append(
                f'<text x="{MARGIN + 8}" y="{y1 + PANEL_HEIGHT - 8}" fill="#8b98ab" font-family="Segoe UI, Arial" font-size="11">'
                f'window: {ws:.2f}–{we:.2f}s ({escape(str(window.get("type", "")))})</text>'
            )

    # Панель 2: движение/аудио по сегментам таймлайна
    y2 = y1 + PANEL_HEIGHT + 30
    parts.append(f'<rect x="{MARGIN}" y="{y2}" width="{plot_w}" height="{PANEL_HEIGHT}" fill="#151a23" stroke="#2a3342" />')
    parts.append(f'<text x="{MARGIN + 8}" y="{y2 + 18}" fill="#9fb0c8" font-family="Segoe UI, Arial" font-size="12">Движение (оранжевый) и звук (зелёный) по таймлайну</text>')
    by_clip = {str(a.get("clip_id")): a for a in video_analysis}
    segments = timeline.get("segments", [])
    for seg in segments:
        clip = by_clip.get(str(seg.get("clip_id")))
        if not clip:
            continue
        t_in = float(seg.get("timeline_in", 0.0))
        t_out = float(seg.get("timeline_out", t_in))
        s_in = float(seg.get("source_in", 0.0))
        s_out = float(seg.get("source_out", s_in))
        for curve_key, color in (("motion_curve", "#ff9f1c"), ("audio_curve", "#2ec4b6")):
            pts: list[tuple[float, float]] = []
            for p in clip.get(curve_key) or []:
                t = float(p.get("time", 0.0))
                if t < s_in - 1e-6 or t > s_out + 1e-6:
                    continue
                mapped_t = t_in + (t - s_in)
                x = tx(mapped_t)
                y = y2 + PANEL_HEIGHT - 12 - max(0.0, min(1.0, float(p.get("value", 0.0)))) * (PANEL_HEIGHT - 34)
                pts.append((x, y))
            parts.append(_polyline(pts, color, 1.8))
        # Границы сегмента
        parts.append(f'<line x1="{tx(t_in):.1f}" y1="{y2}" x2="{tx(t_in):.1f}" y2="{y2 + PANEL_HEIGHT}" stroke="#3a4658" stroke-width="1" />')

    # Панель 3: события
    y3 = y2 + PANEL_HEIGHT + 30
    parts.append(f'<rect x="{MARGIN}" y="{y3}" width="{plot_w}" height="{PANEL_HEIGHT}" fill="#151a23" stroke="#2a3342" />')
    parts.append(f'<text x="{MARGIN + 8}" y="{y3 + 18}" fill="#9fb0c8" font-family="Segoe UI, Arial" font-size="12">События и привязка к битам</text>')
    for seg in segments:
        tb = seg.get("target_beat")
        if tb is None:
            continue
        x = tx(float(tb))
        se = seg.get("source_event")
        conf = (seg.get("metadata") or {}).get("event_confidence", 0.0)
        parts.append(f'<circle cx="{x:.1f}" cy="{y3 + 90}" r="7" fill="#f72585" />')
        parts.append(f'<line x1="{x:.1f}" y1="{y3 + 97}" x2="{x:.1f}" y2="{y3 + PANEL_HEIGHT - 10}" stroke="#f72585" stroke-width="1.5" />')
        label = f'{seg.get("clip_id")} @ {float(tb):.2f}s (src {float(se) if se is not None else 0:.2f}s)'
        parts.append(f'<text x="{x - 40:.1f}" y="{y3 + 125}" fill="#e8edf5" font-family="Segoe UI, Arial" font-size="10">{escape(label)}</text>')

    # Панель 4: сегменты и кривые скорости
    y4 = y3 + PANEL_HEIGHT + 30
    parts.append(f'<rect x="{MARGIN}" y="{y4}" width="{plot_w}" height="{PANEL_HEIGHT}" fill="#151a23" stroke="#2a3342" />')
    parts.append(f'<text x="{MARGIN + 8}" y="{y4 + 18}" fill="#9fb0c8" font-family="Segoe UI, Arial" font-size="12">Сегменты таймлайна / скорость (пока 1.0x)</text>')
    colors = ["#4361ee", "#7209b7", "#3a86ff", "#8338ec", "#4895ef"]
    for i, seg in enumerate(segments):
        t_in = float(seg.get("timeline_in", 0.0))
        t_out = float(seg.get("timeline_out", t_in))
        x1, x2 = tx(t_in), tx(t_out)
        color = colors[i % len(colors)]
        parts.append(f'<rect x="{x1 + 1:.1f}" y="{y4 + 35}" width="{max(1.0, x2 - x1 - 2):.1f}" height="42" fill="{color}" opacity="0.8" rx="3" />')
        label = f'{i + 1}. {seg.get("clip_id")} ({t_out - t_in:.2f}s)'
        parts.append(f'<text x="{x1 + 6:.1f}" y="{y4 + 60}" fill="#ffffff" font-family="Segoe UI, Arial" font-size="11">{escape(label)}</text>')
        # Кривая скорости: если пусто — плоская линия 1.0x
        speed_pts: list[tuple[float, float]] = []
        curve = seg.get("speed_curve") or []
        if curve:
            for p in curve:
                tt = float(p.get("t", 0.0))
                sp = float(p.get("speed", 1.0))
                speed_pts.append((tx(t_in + tt), y4 + 135 - max(0.0, min(2.5, sp)) * 18))
        else:
            speed_pts = [(x1, y4 + 117), (x2, y4 + 117)]
        parts.append(_polyline(speed_pts, "#ffd166", 2.0))

    parts.append("</svg>")
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), encoding="utf-8")
    return out
