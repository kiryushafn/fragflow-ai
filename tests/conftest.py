from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def ensure_test_media() -> None:
    """Гарантирует наличие синтетических тестовых материалов."""
    root = Path(__file__).resolve().parents[1]
    assets = root / "assets" / "test_media"
    clips = [assets / "clips" / f"clip_0{i}.mp4" for i in (1, 2, 3)]
    music = assets / "music" / "test_track.wav"
    if not all(p.exists() for p in clips) or not music.exists():
        from scripts.generate_test_media import main as generate

        generate()
