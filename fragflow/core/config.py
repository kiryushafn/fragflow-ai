from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки приложения. Значения берутся из env/.env с разумными дефолтами."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "FragflowAI"
    app_env: Literal["development", "production", "test"] = "development"
    debug: bool = True
    log_level: str = "INFO"

    project_root: Path = Field(default=Path("."))
    storage_dir: Path = Field(default=Path("./storage_data"))
    tmp_dir: Path = Field(default=Path("./tmp"))
    output_dir: Path = Field(default=Path("./output"))
    assets_dir: Path = Field(default=Path("./assets"))

    telegram_bot_token: str | None = None
    telegram_mode: str = "polling"
    telegram_max_upload_mb: int = 20
    telegram_max_send_mb: int = 50
    telegram_api_server: str | None = None

    miniapp_host: str = "127.0.0.1"
    miniapp_port: int = 8088
    miniapp_public_url: str | None = None
    miniapp_dev_mode: bool = False
    miniapp_init_data_max_age_seconds: int = 86400
    miniapp_draft_ttl_hours: int = 6

    default_fps: int = 60
    default_resolution: str = "1920x1080"
    max_clip_duration_seconds: int = 120
    max_total_duration_seconds: int = 1200
    max_clips: int = 30
    max_output_duration_seconds: int = 90

    render_profile: Literal["low", "balanced", "high", "ultra"] = "balanced"
    use_nvenc: Literal["auto", "on", "off"] = "auto"
    use_gpu_effects: Literal["auto", "on", "off"] = "auto"
    max_parallel_renders: int = 1

    target_lufs: float = -14.0
    true_peak_dbtp: float = -1.0

    keep_source_hours: int = 24
    keep_result_hours: int = 72

    def resolve_path(self, path: Path) -> Path:
        """Преобразует относительный путь в абсолютный относительно project_root."""
        if path.is_absolute():
            return path
        root = self.project_root
        if not root.is_absolute():
            # project_root относительно текущей рабочей директории
            root = Path.cwd() / root
        return (root / path).resolve()

    @property
    def storage_path(self) -> Path:
        return self.resolve_path(self.storage_dir)

    @property
    def tmp_path(self) -> Path:
        return self.resolve_path(self.tmp_dir)

    @property
    def output_path(self) -> Path:
        return self.resolve_path(self.output_dir)

    @property
    def assets_path(self) -> Path:
        return self.resolve_path(self.assets_dir)

    def ensure_dirs(self) -> None:
        for p in (self.storage_path, self.tmp_path, self.output_path, self.assets_path):
            p.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
