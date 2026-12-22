from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from operator import itemgetter
from typing import Any
from urllib.parse import parse_qsl

from .errors import MiniAppError

MAX_INIT_DATA_LENGTH = 16_384
FUTURE_SKEW_SECONDS = 300


class InitDataError(MiniAppError):
    """Невалидные или просроченные данные Telegram WebApp."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=401)


@dataclass(frozen=True)
class MiniAppUser:
    id: int
    first_name: str = ""
    last_name: str | None = None
    username: str | None = None
    language_code: str | None = None
    photo_url: str | None = None
    is_premium: bool | None = None

    @property
    def display_name(self) -> str:
        parts = [p for p in (self.first_name, self.last_name) if p]
        return " ".join(parts) or (self.username or f"id{self.id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "username": self.username,
            "language_code": self.language_code,
            "photo_url": self.photo_url,
            "is_premium": self.is_premium,
        }


def _data_check_string(parsed: dict[str, str]) -> str:
    return "\n".join(f"{key}={value}" for key, value in sorted(parsed.items(), key=itemgetter(0)))


def _hash_matches(token: str, data_check_string: str, received_hash: str) -> bool:
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    calculated = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(calculated, received_hash.strip().lower())


def validate_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = 86_400,
    now: float | None = None,
) -> MiniAppUser:
    """Проверяет подпись Telegram WebApp initData и возвращает пользователя.

    Подпись: HMAC-SHA256 по data-check-string (все поля кроме hash, по алфавиту).
    Начиная с Bot API 8.0 Telegram добавляет поле signature; принимаем подпись как
    с ним, так и без него (оба варианта используют один и тот же секрет).
    """
    if not bot_token:
        raise InitDataError("Токен бота не настроен — проверка Mini App невозможна.")
    if not init_data or len(init_data) > MAX_INIT_DATA_LENGTH:
        raise InitDataError("Откройте приложение через Telegram: нет данных авторизации.")
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError as exc:
        raise InitDataError("Некорректные данные авторизации Telegram.") from exc

    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise InitDataError("В данных авторизации Telegram нет подписи.")

    candidates = [_data_check_string(parsed)]
    if "signature" in parsed:
        without_signature = {k: v for k, v in parsed.items() if k != "signature"}
        candidates.append(_data_check_string(without_signature))
    if not any(_hash_matches(bot_token, dcs, received_hash) for dcs in candidates):
        raise InitDataError("Подпись Telegram не совпала. Перезапустите мини-приложение.")

    try:
        auth_date = int(parsed.get("auth_date") or 0)
    except ValueError as exc:
        raise InitDataError("Некорректная дата авторизации Telegram.") from exc
    current = time.time() if now is None else float(now)
    if auth_date <= 0:
        raise InitDataError("В данных авторизации Telegram нет даты.")
    if auth_date > current + FUTURE_SKEW_SECONDS:
        raise InitDataError("Дата авторизации Telegram из будущего.")
    if max_age_seconds > 0 and current - auth_date > max_age_seconds:
        raise InitDataError("Сессия Telegram устарела. Перезапустите мини-приложение.")

    raw_user = parsed.get("user")
    if not raw_user:
        raise InitDataError("В данных Telegram нет пользователя.")
    try:
        user = json.loads(raw_user)
    except json.JSONDecodeError as exc:
        raise InitDataError("Некорректные данные пользователя Telegram.") from exc
    if not isinstance(user, dict):
        raise InitDataError("Некорректные данные пользователя Telegram.")
    try:
        user_id = int(user.get("id") or 0)
    except (TypeError, ValueError) as exc:
        raise InitDataError("Некорректный идентификатор пользователя Telegram.") from exc
    if user_id <= 0:
        raise InitDataError("Некорректный идентификатор пользователя Telegram.")

    return MiniAppUser(
        id=user_id,
        first_name=str(user.get("first_name") or ""),
        last_name=user.get("last_name"),
        username=user.get("username"),
        language_code=user.get("language_code"),
        photo_url=user.get("photo_url"),
        is_premium=user.get("is_premium"),
    )
