from __future__ import annotations

import sys

from fragflow.core.config import get_settings
from fragflow.core.logging import setup_logging

from .runtime import BotConfigError, run_bot


def main() -> int:
    settings = get_settings()
    setup_logging(settings.log_level)
    try:
        run_bot(settings)
    except BotConfigError as exc:
        print(f"Ошибка конфигурации бота: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
