from __future__ import annotations

from typing import Callable

from .base import BaseGameDetector
from .generic.detector import GenericGameDetector

SUPPORTED_GAMES = {
    "cs2": "Counter-Strike 2",
    "valorant": "Valorant",
    "dota2": "Dota 2",
    "fortnite": "Fortnite",
    "pubg": "PUBG: Battlegrounds",
    "pubg_mobile": "PUBG Mobile",
    "minecraft": "Minecraft",
    "standoff2": "Standoff 2",
    "generic": "Другая игра",
}

_ALIASES = {
    "counter-strike": "cs2",
    "counter-strike 2": "cs2",
    "counter_strike": "cs2",
    "counter_strike_2": "cs2",
    "counterstrike": "cs2",
    "counterstrike 2": "cs2",
    "csgo": "cs2",
    "cs:go": "cs2",
    "dota": "dota2",
    "dota 2": "dota2",
    "dota_2": "dota2",
    "pubgm": "pubg_mobile",
    "pubg-mobile": "pubg_mobile",
    "pubg mobile": "pubg_mobile",
    "pubg: battlegrounds": "pubg",
    "standoff": "standoff2",
    "standoff 2": "standoff2",
    "standoff_2": "standoff2",
    "other": "generic",
    "другая игра": "generic",
}

_FACTORIES: dict[str, Callable[[str], BaseGameDetector]] = {}


def normalize_game(game: str | None) -> str:
    key = (game or "generic").strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in SUPPORTED_GAMES else "generic"


def register_detector(game: str, factory: Callable[[str], BaseGameDetector]) -> None:
    """Регистрирует специализированный детектор (для Phase 8)."""
    _FACTORIES[normalize_game(game)] = factory


def get_detector(game: str | None = "generic") -> BaseGameDetector:
    key = normalize_game(game)
    if key in _FACTORIES:
        return _FACTORIES[key](key)
    # Пока специализированных детекторов нет — используем универсальный fallback.
    return GenericGameDetector(game=key)
