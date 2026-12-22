from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from fragflow.core.exceptions import RenderCancelled, TimelineError
from fragflow.core.logging import get_logger
from fragflow.engine.analysis import analyze_clip
from fragflow.engine.games import get_detector, normalize_game
from fragflow.engine.music import analyze_music
from fragflow.engine.rendering.timeline_render import render_timeline
from fragflow.engine.timeline import plan_timeline

logger = get_logger(__name__)

PipelineProgressCallback = Callable[[float, str], None]


@dataclass(slots=True)
class MontageRequest:
    """Параметры автоматического монтажа (не зависит от Telegram/CLI)."""

    clips: list[str]
    music: str | None = None
    game: str = "generic"
    style: str = "clean"
    duration: float = 30.0
    width: int = 1280
    height: int = 720
    fps: int = 30
    seed: int = 42
    format: str = "16:9"
    order: Literal["auto", "preserve"] = "auto"
    use_nvenc: Literal["auto", "on", "off"] = "auto"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Рендер отменён пользователем")


def run_auto_montage(
    request: MontageRequest,
    work_dir: str | Path,
    progress_callback: PipelineProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Полный автоматический цикл: анализ -> таймлайн -> рендер -> артефакты.

    Возвращает словарь с результатом рендера и путями к артефактам. При ошибке
    или отмене частично созданный result.mp4 удаляется.
    """
    if not request.clips:
        raise TimelineError("Не передано ни одного клипа")
    if request.duration <= 0 or request.duration > 90.0:
        raise TimelineError("Длительность должна быть в диапазоне (0, 90] секунд")
    if request.fps <= 0:
        raise TimelineError("FPS должен быть положительным")

    def report(fraction: float, stage: str) -> None:
        if progress_callback is not None:
            progress_callback(max(0.0, min(1.0, float(fraction))), stage)

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    artifacts = work / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    output = work / "result.mp4"

    try:
        _check_cancel(cancel_event)
        report(0.01, "Подготовка")

        game = normalize_game(request.game)
        detector = get_detector(game)
        analyses = []
        clip_paths = [str(Path(c).resolve()) for c in request.clips]
        for i, clip_path in enumerate(clip_paths, start=1):
            _check_cancel(cancel_event)
            report(0.02 + 0.33 * (i - 1) / len(clip_paths), f"Анализ клипа {i}/{len(clip_paths)}")
            analyses.append(detector.analyze_clip(clip_path, clip_id=f"clip_{i:03d}"))
            report(0.02 + 0.33 * i / len(clip_paths), f"Клип {i}/{len(clip_paths)} проанализирован")

        music_map = None
        if request.music:
            _check_cancel(cancel_event)
            report(0.36, "Анализ музыки")
            music_map = analyze_music(request.music, target_duration=request.duration)
            _check_cancel(cancel_event)
            report(0.46, "Музыка проанализирована")
        else:
            report(0.46, "Музыка не выбрана")

        _check_cancel(cancel_event)
        report(0.48, "Построение таймлайна")
        timeline = plan_timeline(
            analyses,
            music_map,
            target_duration=request.duration,
            style=request.style,
            seed=request.seed,
            fps=request.fps,
            width=request.width,
            height=request.height,
            game=game,
            order_mode=request.order,
        )
        _check_cancel(cancel_event)
        report(0.55, "Таймлайн готов")

        # Артефакты анализа сохраняются до рендера: даже при отмене видно, что было запланировано.
        _save_json(artifacts / "video_analysis.json", [a.to_dict() for a in analyses])
        _save_json(artifacts / "music_analysis.json", music_map.to_dict() if music_map else None)
        _save_json(artifacts / "events.json", [e.to_dict() for a in analyses for e in a.events])
        _save_json(artifacts / "timeline.json", timeline.to_dict())
        project = request.to_dict()
        project["clips"] = clip_paths
        project["music"] = str(Path(request.music).resolve()) if request.music else None
        project["game"] = game
        _save_json(artifacts / "project.json", project)

        def render_progress(fraction: float, _frames: int = 0) -> None:
            report(0.55 + 0.43 * max(0.0, min(1.0, float(fraction))), "Рендер видео")

        render_report = render_timeline(
            timeline,
            output,
            use_nvenc=request.use_nvenc,
            progress_callback=render_progress,
            cancel_event=cancel_event,
        )
        _check_cancel(cancel_event)
        report(0.99, "Проверка результата")

        _save_json(artifacts / "render_report.json", render_report)
        _save_json(work / "result.report.json", render_report)

        result_info = render_report.get("result", {}) or {}
        report(1.0, "Готово")
        logger.info(
            "Автомонтаж завершён: %s, %.2f c, %.1f КБ",
            output,
            float(result_info.get("duration") or timeline.duration),
            output.stat().st_size / 1024.0,
        )
        return {
            "ok": True,
            "output": str(output.resolve()),
            "duration": float(result_info.get("duration") or timeline.duration),
            "size_bytes": output.stat().st_size,
            "width": timeline.width,
            "height": timeline.height,
            "fps": timeline.fps,
            "style": timeline.style,
            "game": timeline.game,
            "segments": len(timeline.segments),
            "warnings": list(timeline.metadata.get("warnings", [])),
            "artifacts_dir": str(artifacts.resolve()),
            "timeline": timeline.to_dict(),
            "report": render_report,
        }
    except BaseException:
        # Не оставляем битый/недописанный результат после ошибки или отмены.
        try:
            if output.exists():
                output.unlink()
            report_json = work / "result.report.json"
            if report_json.exists():
                report_json.unlink()
        except OSError:
            logger.warning("Не удалось удалить частичный результат: %s", output)
        raise
