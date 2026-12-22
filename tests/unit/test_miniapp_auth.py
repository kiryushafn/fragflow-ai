from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from fragflow.miniapp.auth import InitDataError, validate_init_data

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


def _sign(fields: dict[str, str], token: str = TOKEN) -> str:
    dcs = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(secret, dcs.encode("utf-8"), hashlib.sha256).hexdigest()


def make_init_data(
    token: str = TOKEN,
    *,
    user: dict | None = None,
    auth_date: float | None = None,
    extra: dict[str, str] | None = None,
    include_signature: bool = False,
) -> str:
    payload_user = user if user is not None else {
        "id": 1001,
        "first_name": "Кирилл",
        "last_name": "Тестов",
        "username": "tester",
        "language_code": "ru",
    }
    fields: dict[str, str] = {
        "auth_date": str(int(time.time() if auth_date is None else auth_date)),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(payload_user, ensure_ascii=False, separators=(",", ":")),
    }
    if include_signature:
        fields["signature"] = "test_signature_value"
    if extra:
        fields.update(extra)
    fields["hash"] = _sign(fields, token)
    return urlencode(fields)


def test_valid_init_data_returns_user_and_accepts_signature_field() -> None:
    for include_signature in (False, True):
        user = validate_init_data(make_init_data(include_signature=include_signature), TOKEN)
        assert user.id == 1001
        assert user.username == "tester"
        assert user.display_name == "Кирилл Тестов"
        assert user.to_dict()["language_code"] == "ru"

    # Кириллица в имени корректно переживает URL-кодирование и проверку подписи.
    data = make_init_data(user={"id": 42, "first_name": "Игрок"})
    assert validate_init_data(data, TOKEN).display_name == "Игрок"


def test_tampering_and_wrong_token_are_rejected() -> None:
    data = make_init_data()
    with pytest.raises(InitDataError) as exc_info:
        validate_init_data(data, "999:wrong-token")
    assert "подпись" in exc_info.value.message.lower()
    assert exc_info.value.status == 401

    tampered = data.replace("1001", "2002")
    with pytest.raises(InitDataError):
        validate_init_data(tampered, TOKEN)

    # Без поля hash подписи нет.
    from urllib.parse import parse_qsl

    fields = dict(parse_qsl(data))
    fields.pop("hash")
    with pytest.raises(InitDataError) as exc_info:
        validate_init_data(urlencode(fields), TOKEN)
    assert "подписи" in exc_info.value.message.lower()


def test_expired_future_and_missing_fields_are_rejected() -> None:
    now = 2_000_000_000.0
    old = make_init_data(auth_date=now - 90_000)
    with pytest.raises(InitDataError) as exc_info:
        validate_init_data(old, TOKEN, max_age_seconds=86_400, now=now)
    assert "устарела" in exc_info.value.message.lower()

    # В пределах max_age — принимается.
    fresh = make_init_data(auth_date=now - 80_000)
    assert validate_init_data(fresh, TOKEN, max_age_seconds=86_400, now=now).id == 1001

    future = make_init_data(auth_date=now + 600)
    with pytest.raises(InitDataError) as exc_info:
        validate_init_data(future, TOKEN, max_age_seconds=86_400, now=now)
    assert "будущего" in exc_info.value.message.lower()

    for bad_user in ({"id": 0, "first_name": "x"}, {"first_name": "no id"}, {"id": -5}):
        bad = make_init_data(user=bad_user)
        with pytest.raises(InitDataError):
            validate_init_data(bad, TOKEN)

    for raw in ("", "not-a-query", "auth_date=1&user=%7B%7D"):
        with pytest.raises(InitDataError):
            validate_init_data(raw, TOKEN)

    with pytest.raises(InitDataError):
        validate_init_data(make_init_data(), "")
