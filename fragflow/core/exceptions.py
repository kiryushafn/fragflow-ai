class FragflowError(Exception):
    """Базовая ошибка FRAGFLOW."""


class MediaError(FragflowError):
    """Ошибка чтения/валидации медиа."""


class FFmpegError(FragflowError):
    """Ошибка запуска FFmpeg/FFprobe."""


class RenderError(FragflowError):
    """Ошибка рендеринга."""


class AnalysisError(FragflowError):
    """Ошибка анализа."""


class TimelineError(FragflowError):
    """Ошибка построения/валидации таймлайна."""


class RenderCancelled(RenderError):
    """Рендер отменён пользователем."""
