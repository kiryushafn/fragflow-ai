from .base import BaseGameDetector
from .registry import SUPPORTED_GAMES, get_detector, normalize_game, register_detector

__all__ = ["BaseGameDetector", "SUPPORTED_GAMES", "get_detector", "normalize_game", "register_detector"]
