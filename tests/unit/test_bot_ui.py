from __future__ import annotations

from pathlib import Path

import pytest

from fragflow.bot import keyboards, texts
from fragflow.bot.constants import FORMAT_OPTIONS, format_resolution


def _all_callbacks(markup) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def test_all_keyboards_fit_telegram_callback_limit() -> None:
    markups = [
        keyboards.main_menu_keyboard(),
        keyboards.game_keyboard(),
        keyboards.style_keyboard(),
        keyboards.duration_keyboard(),
        keyboards.format_keyboard(),
        keyboards.clips_keyboard(),
        keyboards.music_keyboard(),
        keyboards.confirm_keyboard(),
        keyboards.cancel_job_keyboard("j261231235959abcd"),
        keyboards.after_result_keyboard(),
        keyboards.back_to_menu_keyboard(),
    ]
    callbacks = [cb for m in markups for cb in _all_callbacks(m)]
    assert callbacks
    assert all(cb is not None and 0 < len(cb.encode("utf-8")) <= 64 for cb in callbacks)
    assert "menu:create" in callbacks
    assert "job:start" in callbacks
    assert "job:cancel:j261231235959abcd" in callbacks


def test_format_resolution_and_confirm_text_are_escaped() -> None:
    assert format_resolution("16:9") == (1280, 720)
    assert format_resolution("9:16") == (720, 1280)
    assert format_resolution("1:1") == (1080, 1080)
    assert format_resolution("4:5") == (1080, 1350)
    assert set(FORMAT_OPTIONS) == {"16:9", "9:16", "1:1", "4:5"}

    data = {
        "game": "cs2",
        "style": "clean",
        "duration": 30,
        "format": "9:16",
        "clips": [
            {"file": "clip_001.mp4", "name": "<script>alert(1)</script>.mp4", "duration": 5.5},
            {"file": "clip_002.mp4", "name": "second.mp4", "duration": 4.5},
        ],
        "music": {"file": "music.mp3", "name": "track & bass.mp3", "duration": 20.0},
    }
    text = texts.confirm_text(data)
    assert "track &amp; bass.mp3" in text
    assert "Counter-Strike 2" in text
    assert "720×1280" in text
    assert "10.0 c" in text
    assert "<script>" not in text

    clips_text = texts.clips_status_text(data["clips"], 30)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;.mp4" in clips_text
    assert "<script>" not in clips_text


def test_miniapp_buttons_appear_only_with_public_url() -> None:
    plain = keyboards.main_menu_keyboard()
    plain_buttons = [button for row in plain.inline_keyboard for button in row]
    assert all(button.web_app is None for button in plain_buttons)
    assert all(button.web_app is None for row in keyboards.back_to_menu_keyboard().inline_keyboard for button in row)

    url = "https://fragflow.example.trycloudflare.com"
    markup = keyboards.main_menu_keyboard(url)
    top = markup.inline_keyboard[0][0]
    assert top.web_app is not None and top.web_app.url == url
    assert "мини-приложение" in top.text.lower()
    rest = [button.callback_data for row in markup.inline_keyboard[1:] for button in row]
    assert "menu:create" in rest and "menu:help" in rest

    app_markup = keyboards.miniapp_keyboard(url)
    assert len(app_markup.inline_keyboard) == 1
    assert app_markup.inline_keyboard[0][0].web_app.url == url

    back = keyboards.back_to_menu_keyboard(url)
    assert back.inline_keyboard[0][0].web_app.url == url
    assert back.inline_keyboard[1][0].callback_data == "menu:home"


def test_progress_and_result_texts() -> None:
    assert texts.progress_bar(0.0) == "░" * 10
    assert texts.progress_bar(0.5) == "█" * 5 + "░" * 5
    assert texts.progress_bar(1.5) == "█" * 10
    progress = texts.progress_text(0.42, "Рендер видео", "j1")
    assert "42%" in progress and "Рендер видео" in progress and "j1" in progress

    result = {
        "duration": 12.0,
        "width": 1280,
        "height": 720,
        "fps": 30,
        "game": "cs2",
        "style": "clean",
        "size_bytes": 2 * 1024 * 1024,
        "warnings": ["Музыка не передана: <тест>"],
    }
    caption = texts.result_caption("j1", result)
    assert "FRAGFLOW AI" in caption
    assert "12.0 c" in caption
    assert "2.0 МБ" in caption
    assert "&lt;тест&gt;" in caption
    assert len(caption) <= 1000
    failed = texts.failed_text("j1", "Ошибка <b>")
    assert "Ошибка &lt;b&gt;" in failed
    too_large = texts.result_too_large_text("j1", 55.5, 50)
    assert "55.5 МБ" in too_large and "50 МБ" in too_large
