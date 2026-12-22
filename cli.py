from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table

# Гарантируем импорт локальных пакетов при запуске `python cli.py ...`
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fragflow.core.config import get_settings
from fragflow.core.logging import setup_logging
from fragflow.engine.analysis import ClipAnalysis, analyze_clip
from fragflow.engine.games import get_detector, normalize_game
from fragflow.engine.media.ingest import discover_video_inputs
from fragflow.engine.media.probe import probe_media
from fragflow.engine.music import analyze_music
from fragflow.engine.pipeline import MontageRequest, run_auto_montage
from fragflow.engine.quality import generate_debug_svg
from fragflow.engine.rendering.basic import RenderOptions, parse_resolution, render_basic_montage
from fragflow.engine.rendering.timeline_render import render_timeline
from fragflow.engine.timeline import Timeline, plan_timeline

app = typer.Typer(add_completion=False, help="FRAGFLOW AI CLI (Phase 2 MVP)")
console = Console()


@app.callback()
def main(log_level: str = typer.Option("INFO", help="Уровень логирования")) -> None:
    setup_logging(log_level)


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_json(path: Path) -> Any:
    # utf-8-sig поддерживает файлы с BOM (например, созданные Windows PowerShell)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _analyze_clips(input_path: Path | list[Path], game: str, max_clips: int = 30) -> list[ClipAnalysis]:
    if isinstance(input_path, list):
        files = [Path(p) for p in input_path]
        missing = [str(p) for p in files if not p.exists()]
        if missing:
            raise typer.BadParameter("Файлы не найдены: " + ", ".join(missing))
    else:
        files = discover_video_inputs(input_path)
    if not files:
        raise typer.BadParameter(f"Не найдено видеофайлов: {input_path}")
    files = files[:max_clips]
    detector = get_detector(game)
    analyses: list[ClipAnalysis] = []
    for i, file in enumerate(files, start=1):
        console.print(f"[cyan]Анализ клипа {i}/{len(files)}:[/cyan] {file.name}")
        analysis = detector.analyze_clip(file, clip_id=f"clip_{i:03d}")
        analyses.append(analysis)
    return analyses


def _resolve_output_format(fmt: str, resolution: str) -> tuple[int, int]:
    fmt = fmt.lower().strip()
    if resolution == "1280x720":
        if fmt == "9:16":
            resolution = "720x1280"
        elif fmt == "1:1":
            resolution = "1080x1080"
        elif fmt == "4:5":
            resolution = "1080x1350"
    return parse_resolution(resolution)


@app.command("check-system")
def check_system_cmd() -> None:
    """Проверка окружения (Python, FFmpeg, NVENC, GPU)."""
    from scripts.check_system import collect_system_report

    report = collect_system_report()
    console.print_json(json.dumps(report, ensure_ascii=False))

    table = Table(title="Сводка окружения")
    table.add_column("Компонент")
    table.add_column("Статус")
    ff = report["ffmpeg"]
    gpu = report["gpu"]
    table.add_row("Python", report["platform"]["python"])
    table.add_row("FFmpeg", "OK" if ff["ffmpeg"] else "НЕ НАЙДЕН")
    table.add_row("FFprobe", "OK" if ff["ffprobe"] else "НЕ НАЙДЕН")
    table.add_row("NVENC (h264)", "OK" if report["nvenc"]["h264_nvenc"] else "нет")
    table.add_row("NVIDIA GPU", gpu["gpus"][0]["name"] if gpu["gpus"] else "не обнаружен")
    console.print(table)


@app.command("probe")
def probe_cmd(input: Path = typer.Option(..., "--input", "-i", exists=True, help="Файл для анализа")) -> None:
    """Показать метаданные медиафайла (ffprobe)."""
    info = probe_media(input)
    console.print_json(json.dumps(info.summary(), ensure_ascii=False))


@app.command("analyze-video")
def analyze_video_cmd(
    input: Path = typer.Option(..., "--input", "-i", help="Видеофайл или папка с клипами"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="JSON-файл результата"),
    game: str = typer.Option("generic", help="Игра (влияет только на будущие специализированные детекторы)"),
    max_clips: int = typer.Option(30, help="Максимум клипов"),
) -> None:
    """Анализ клипа(ов): универсальные пики движения/звука и главный момент."""
    analyses = _analyze_clips(input, game, max_clips=max_clips)
    data: Any = analyses[0].to_dict() if len(analyses) == 1 and input.is_file() else [a.to_dict() for a in analyses]

    if output is None:
        if input.is_file():
            output = input.with_suffix(".analysis.json")
        else:
            output = input / "video_analysis.json"
    _save_json(output, data)
    console.print(f"[green]Анализ сохранён:[/green] {output}")
    if isinstance(data, list):
        for a in data:
            main = a.get("main_event")
            if main:
                console.print(
                    f"  {a['clip_id']}: главный пик {main['timestamp']:.2f}s "
                    f"({main['event_type']}, confidence={main['confidence']:.2f})"
                )
    else:
        main = data.get("main_event")
        if main:
            console.print(
                f"  {data['clip_id']}: главный пик {main['timestamp']:.2f}s "
                f"({main['event_type']}, confidence={main['confidence']:.2f})"
            )


@app.command("analyze-music")
def analyze_music_cmd(
    input: Path = typer.Option(..., "--input", "-i", exists=True, help="Музыкальный файл"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="JSON-файл результата"),
    duration: Optional[float] = typer.Option(None, "--duration", help="Целевая длительность для выбора окна"),
) -> None:
    """Анализ музыки: BPM, биты, onsets, секции, лучшее окно."""
    music = analyze_music(input, target_duration=duration)
    if output is None:
        output = input.with_suffix(".music.json")
    _save_json(output, music.to_dict())
    console.print(
        f"[green]Музыка проанализирована:[/green] BPM={music.bpm:.1f}, "
        f"битов={len(music.beats)}, секций={len(music.sections)}"
    )
    console.print(f"  JSON: {output}")


@app.command("create-timeline")
def create_timeline_cmd(
    input: Optional[Path] = typer.Option(None, "--input", "-i", help="Папка/файл с клипами"),
    project: Optional[Path] = typer.Option(None, "--project", help="JSON проекта (клипы/музыка/настройки)"),
    music: Optional[Path] = typer.Option(None, "--music", "-m", help="Музыкальный файл"),
    output: Path = typer.Option(Path("./output/timeline.json"), "--output", "-o", help="JSON таймлайна"),
    game: str = typer.Option("generic", help="Игра"),
    style: str = typer.Option("clean", help="Стиль"),
    duration: float = typer.Option(30.0, help="Целевая длительность (<= 90)"),
    format: str = typer.Option("16:9", help="Формат кадра"),
    resolution: str = typer.Option("1280x720", help="Разрешение"),
    fps: int = typer.Option(30, help="FPS"),
    seed: int = typer.Option(42, help="Seed"),
    order: str = typer.Option("auto", help="auto|preserve"),
) -> None:
    """Анализ клипов и музыки + построение JSON-таймлайна (без рендера)."""
    project_data: dict[str, Any] = {}
    if project is not None:
        project_data = _read_json(project)
    project_clips: list[Path] | None = None
    if input is None and project_data.get("clips"):
        clips_value = project_data["clips"]
        if isinstance(clips_value, str):
            input = Path(clips_value)
        elif isinstance(clips_value, list) and clips_value:
            project_clips = [Path(c) for c in clips_value]
    if music is None and project_data.get("music"):
        music = Path(project_data["music"])
    game = str(project_data.get("game", game))
    style = str(project_data.get("style", style))
    duration = float(project_data.get("duration", duration))
    format = str(project_data.get("format", format))
    resolution = str(project_data.get("resolution", resolution))
    fps = int(project_data.get("fps", fps))
    seed = int(project_data.get("seed", seed))
    order = str(project_data.get("order", order))
    if input is None and project_clips is None:
        raise typer.BadParameter("Укажите --input или --project с полем clips")

    if duration > 90.0:
        raise typer.BadParameter("Максимальная длительность — 90 секунд")
    width, height = _resolve_output_format(format, resolution)

    analyses = _analyze_clips(project_clips if input is None else input, game)
    music_map = None
    if music is not None:
        console.print(f"[cyan]Анализ музыки:[/cyan] {music.name}")
        music_map = analyze_music(music, target_duration=duration)

    timeline = plan_timeline(
        analyses,
        music_map,
        target_duration=duration,
        style=style,
        seed=seed,
        fps=fps,
        width=width,
        height=height,
        game=normalize_game(game),
        order_mode=order,  # type: ignore[arg-type]
    )
    _save_json(output, timeline.to_dict())
    console.print(
        f"[green]Таймлайн создан:[/green] {timeline.duration:.2f}s, "
        f"сегментов={len(timeline.segments)}, seed={seed}"
    )
    for warning in timeline.metadata.get("warnings", []):
        console.print(f"[yellow]Предупреждение:[/yellow] {warning}")
    console.print(f"  JSON: {output}")


@app.command("render-timeline")
def render_timeline_cmd(
    input: Path = typer.Option(..., "--input", "-i", exists=True, help="JSON таймлайна"),
    output: Path = typer.Option(Path("./output/result.mp4"), "--output", "-o", help="Выходной MP4"),
    use_nvenc: str = typer.Option("auto", help="auto|on|off"),
) -> None:
    """Рендер готового таймлайна в MP4."""
    data = _read_json(input)
    timeline = Timeline.from_dict(data)
    console.print(f"[bold]FRAGFLOW[/bold] Рендер таймлайна: {len(timeline.segments)} сегментов -> {output}")
    report = render_timeline(timeline, output, use_nvenc=use_nvenc)  # type: ignore[arg-type]
    console.print("[green]Готово.[/green]")
    console.print_json(json.dumps(report, ensure_ascii=False))


@app.command("render")
def render_cmd(
    input: Path = typer.Option(..., "--input", "-i", help="Файл или папка с клипами"),
    music: Optional[Path] = typer.Option(None, "--music", "-m", help="Музыкальный файл"),
    output: Path = typer.Option(Path("./output/result.mp4"), "--output", "-o", help="Выходной MP4"),
    game: str = typer.Option("generic", help="Игра"),
    style: str = typer.Option("clean", help="Стиль"),
    duration: float = typer.Option(30.0, help="Макс. длительность результата (сек), <= 90"),
    format: str = typer.Option("16:9", help="Формат (16:9, 9:16, 1:1, 4:5)"),
    resolution: str = typer.Option("1280x720", help="Разрешение, например 1280x720 или 1080p"),
    fps: int = typer.Option(30, help="FPS результата"),
    intensity: int = typer.Option(50, help="Интенсивность (зарезервировано для эффектов)"),
    seed: int = typer.Option(42, help="Seed монтажа"),
    use_nvenc: str = typer.Option("auto", help="auto|on|off"),
    engine: str = typer.Option("auto", help="auto|basic"),
    order: str = typer.Option("auto", help="auto|preserve"),
    artifacts_dir: Optional[Path] = typer.Option(None, "--artifacts-dir", help="Куда сохранить JSON анализа/таймлайна"),
) -> None:
    """Рендер ролика. auto = анализ + beat-sync таймлайн, basic = простая склейка."""
    settings = get_settings()
    if duration > settings.max_output_duration_seconds:
        raise typer.BadParameter(f"Длительность не должна превышать {settings.max_output_duration_seconds} сек")
    width, height = _resolve_output_format(format, resolution)

    if engine == "basic":
        opts = RenderOptions(
            target_width=width,
            target_height=height,
            fps=fps,
            max_duration_seconds=duration,
            music_path=music,
            game=game,
            style=style,
            seed=seed,
            use_nvenc=use_nvenc,  # type: ignore[arg-type]
        )
        console.print(f"[bold]FRAGFLOW[/bold] Базовый рендер: {input} -> {output}")
        report = render_basic_montage(input, output, opts)
        console.print("[green]Готово.[/green]")
        console.print_json(json.dumps(report, ensure_ascii=False))
        return

    if engine != "auto":
        raise typer.BadParameter("engine должен быть auto или basic")

    console.print("[bold]FRAGFLOW[/bold] Автоматический монтаж: анализ + beat-sync + рендер")
    clips = discover_video_inputs(input)[: settings.max_clips]
    if not clips:
        raise typer.BadParameter(f"Не найдено видеофайлов: {input}")
    if music is not None and not music.is_file():
        raise typer.BadParameter(f"Музыкальный файл не найден: {music}")
    if order not in {"auto", "preserve"}:
        raise typer.BadParameter("order должен быть auto или preserve")
    if use_nvenc not in {"auto", "on", "off"}:
        raise typer.BadParameter("use_nvenc должен быть auto, on или off")

    request = MontageRequest(
        clips=[str(p) for p in clips],
        music=str(music) if music is not None else None,
        game=normalize_game(game),
        style=style,
        duration=float(duration),
        width=width,
        height=height,
        fps=int(fps),
        seed=int(seed),
        format=format,
        order=order,  # type: ignore[arg-type]
        use_nvenc=use_nvenc,  # type: ignore[arg-type]
    )
    artifacts = artifacts_dir or (output.parent / f"{output.stem}_artifacts")
    artifacts.parent.mkdir(parents=True, exist_ok=True)
    last_stage: list[str | None] = [None]

    def on_progress(fraction: float, stage: str) -> None:
        if stage != last_stage[0]:
            console.print(f"[cyan]{int(fraction * 100):3d}%[/cyan] {stage}")
            last_stage[0] = stage

    # Пайплайн пишет результат и артефакты в рабочий каталог, затем переносим их
    # в места, указанные пользователем (--output и --artifacts-dir).
    with tempfile.TemporaryDirectory(prefix="fragflow_render_", dir=str(artifacts.parent)) as tmp:
        work = Path(tmp)
        result = run_auto_montage(request, work, progress_callback=on_progress)
        artifacts.mkdir(parents=True, exist_ok=True)
        for item in (work / "artifacts").iterdir():
            target = artifacts / item.name
            if target.exists():
                target.unlink()
            shutil.move(str(item), str(target))
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work / "result.mp4"), str(output))

    console.print(f"[cyan]Артефакты анализа:[/cyan] {artifacts}")
    for warning in result.get("warnings", []):
        console.print(f"[yellow]Предупреждение:[/yellow] {warning}")
    console.print("[green]Готово.[/green]")
    console.print_json(json.dumps(result["report"], ensure_ascii=False))


@app.command("debug-plot")
def debug_plot_cmd(
    artifacts_dir: Path = typer.Option(..., "--artifacts-dir", exists=True, help="Папка с JSON-артефактами анализа"),
    output: Path = typer.Option(Path("./output/debug_timeline.svg"), "--output", "-o", help="Выходной SVG"),
) -> None:
    """Сгенерировать SVG-диаграмму: музыка, движение, события, сегменты."""
    video_analysis = _read_json(artifacts_dir / "video_analysis.json")
    music_path = artifacts_dir / "music_analysis.json"
    music_analysis = _read_json(music_path) if music_path.exists() else None
    timeline = _read_json(artifacts_dir / "timeline.json")
    out = generate_debug_svg(video_analysis, music_analysis, timeline, output)
    console.print(f"[green]Диаграмма сохранена:[/green] {out}")


@app.command("bot")
def bot_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Проверить конфигурацию без запуска polling"),
    api_server: Optional[str] = typer.Option(
        None, "--api-server", help="Локальный Bot API Server (переопределяет TELEGRAM_API_SERVER)"
    ),
) -> None:
    """Запустить Telegram-бота (aiogram 3, long polling) или проверить конфигурацию."""
    from fragflow.bot.runtime import BotConfigError, check_bot_config, run_bot

    settings = get_settings()
    if api_server:
        settings.telegram_api_server = api_server

    if dry_run:
        report = check_bot_config(settings)
        console.print_json(json.dumps(report, ensure_ascii=False))
        if not report["ok"]:
            if not report["token_configured"]:
                console.print(
                    "[red]TELEGRAM_BOT_TOKEN не задан.[/red] Скопируйте .env.example в .env "
                    "и укажите токен от @BotFather."
                )
            if not report["mode_supported"]:
                console.print(
                    f"[red]Режим TELEGRAM_MODE={report['mode']!r} не поддерживается.[/red] "
                    "Используйте polling."
                )
            raise typer.Exit(code=1)
        console.print("[green]Конфигурация бота корректна. Можно запускать: python cli.py bot[/green]")
        return

    console.print("[bold]FRAGFLOW[/bold] Запуск Telegram-бота (polling). Остановка: Ctrl+C.")
    try:
        run_bot(settings)
    except BotConfigError as exc:
        console.print(f"[red]Ошибка конфигурации бота:[/red] {exc}")
        raise typer.Exit(code=2)
    except Exception as exc:
        console.print(f"[red]Бот остановлен из-за ошибки:[/red] {exc}")
        raise typer.Exit(code=1)


@app.command("miniapp")
def miniapp_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Проверить конфигурацию без запуска"),
    host: Optional[str] = typer.Option(None, "--host", help="Адрес прослушивания (переопределяет MINIAPP_HOST)"),
    port: Optional[int] = typer.Option(None, "--port", help="Порт (переопределяет MINIAPP_PORT)"),
    public_url: Optional[str] = typer.Option(
        None, "--public-url", help="Публичный HTTPS-адрес (переопределяет MINIAPP_PUBLIC_URL)"
    ),
    dev: bool = typer.Option(False, "--dev", help="Dev-режим без Telegram (только localhost)"),
    dev_user: Optional[int] = typer.Option(
        None, "--dev-user", help="Показать в dry-run dev-ссылку для пользователя с этим id"
    ),
) -> None:
    """Запустить Mini App вместе с ботом (встроенный aiohttp-сервер + long polling)."""
    from fragflow.miniapp.runner import MiniAppConfigError, check_miniapp_config, run_miniapp
    from fragflow.miniapp.server import public_host_port

    settings = get_settings()
    if host is not None:
        settings.miniapp_host = host
    if port is not None:
        settings.miniapp_port = port
    if public_url is not None:
        settings.miniapp_public_url = public_url or None
    if dev:
        settings.miniapp_dev_mode = True

    if dry_run:
        report = check_miniapp_config(settings)
        console.print_json(json.dumps(report, ensure_ascii=False))
        if not report["ok"]:
            if not report["token_configured"]:
                console.print(
                    "[red]TELEGRAM_BOT_TOKEN не задан.[/red] Скопируйте .env.example в .env "
                    "и укажите токен от @BotFather."
                )
            if not report["mode_supported"]:
                console.print(
                    f"[red]Режим TELEGRAM_MODE={report['mode']!r} не поддерживается.[/red] "
                    "Используйте polling."
                )
            if not report["public_url_valid"]:
                console.print(
                    "[red]MINIAPP_PUBLIC_URL должен начинаться с https://[/red] "
                    "(Telegram открывает Mini App только по HTTPS)."
                )
            if not report["host"] or not (1 <= int(report["port"]) <= 65535):
                console.print("[red]Проверьте MINIAPP_HOST и MINIAPP_PORT (1..65535).[/red]")
            raise typer.Exit(code=1)
        console.print("[green]Конфигурация Mini App корректна. Запуск: python cli.py miniapp[/green]")
        if not report["public_url"]:
            console.print(
                "[yellow]MINIAPP_PUBLIC_URL не задан:[/yellow] кнопка меню и /app в Telegram не появятся, "
                "пока не укажете публичный HTTPS-адрес туннеля."
            )
        if settings.miniapp_dev_mode:
            console.print(
                "[yellow]Dev-режим включён (только localhost):[/yellow] "
                f"{public_host_port(settings)}/?dev_user={dev_user or 1001}"
            )
        return

    console.print(
        "[bold]FRAGFLOW[/bold] Запуск Mini App и Telegram-бота (polling + HTTP). Остановка: Ctrl+C."
    )
    try:
        run_miniapp(settings)
    except MiniAppConfigError as exc:
        console.print(f"[red]Ошибка конфигурации Mini App:[/red] {exc}")
        raise typer.Exit(code=2)
    except Exception as exc:
        console.print(f"[red]Mini App остановлен из-за ошибки:[/red] {exc}")
        raise typer.Exit(code=1)


@app.command("make-test-media")
def make_test_media_cmd() -> None:
    """Сгенерировать синтетические тестовые клипы и музыку."""
    from scripts.generate_test_media import main as gen

    gen()
    console.print("[green]Тестовые медиафайлы созданы в assets/test_media[/green]")


if __name__ == "__main__":
    app()
