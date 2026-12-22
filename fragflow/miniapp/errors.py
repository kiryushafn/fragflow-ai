from __future__ import annotations


class MiniAppError(Exception):
    """Ошибка API Mini App с HTTP-статусом и понятным русским сообщением."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = int(status)
