from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class FlowStates(StatesGroup):
    """Шаги мастера создания ролика."""

    game = State()
    style = State()
    duration = State()
    format = State()
    clips = State()
    music = State()
    confirm = State()
