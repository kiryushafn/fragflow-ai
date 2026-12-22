"""Запуск Mini App: ``python -m fragflow.miniapp``."""

from __future__ import annotations

from fragflow.core.config import get_settings
from fragflow.core.logging import setup_logging

from .runner import MiniAppConfigError, run_miniapp


def main() -> int:
    settings = get_settings()
    setup_logging(settings.log_level)
    try:
        run_miniapp(settings)
    except MiniAppConfigError as exc:
        print(f"Ошибка конфигурации Mini App: {exc}")
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
