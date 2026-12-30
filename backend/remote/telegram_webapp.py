"""Telegram Mini App `initData` cryptographic verification contract (SPEC §9.1, prepared in v1.0 for v1.1).

Verifies Telegram.WebApp.initData using the official HMAC-SHA256 algorithm:
  secret_key = HMAC_SHA256(key=b"WebAppData", msg=bot_token)
  expected_hash = HMAC_SHA256(key=secret_key, msg=data_check_string).hexdigest()
Then checks freshness (`auth_date` <= max_age_seconds) and confirms that the Telegram user ID is an
owner device previously confirmed on the PC screen in `paired_devices`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import parse_qsl

from . import pairing

MAX_INIT_DATA_AGE_SECONDS = 600


class WebAppAuthError(ValueError):
    pass


def verify_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = MAX_INIT_DATA_AGE_SECONDS,
    now_ts: int | None = None,
) -> dict[str, Any]:
    if not init_data or not bot_token:
        raise WebAppAuthError("Отсутствует initData или токен бота.")

    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    params = dict(pairs)
    provided_hash = params.pop("hash", "").strip().lower()
    if not provided_hash:
        raise WebAppAuthError("В initData отсутствует подпись hash.")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, provided_hash):
        raise WebAppAuthError("Подпись Telegram initData недействительна.")

    try:
        auth_date = int(params.get("auth_date", "0"))
    except ValueError as exc:
        raise WebAppAuthError("Некорректный auth_date в initData.") from exc
    now = int(time.time()) if now_ts is None else int(now_ts)
    if auth_date <= 0 or (now - auth_date) > max_age_seconds or (auth_date - now) > 60:
        raise WebAppAuthError("Подпись Telegram initData устарела.")

    try:
        user_obj = json.loads(params.get("user", "{}"))
    except ValueError as exc:
        raise WebAppAuthError("Некорректное поле user в initData.") from exc
    telegram_user_id = str(user_obj.get("id") or "").strip()
    if not telegram_user_id:
        raise WebAppAuthError("В initData отсутствует идентификатор пользователя.")

    owner = pairing.get_telegram_owner(telegram_user_id)
    if not owner:
        raise WebAppAuthError("Этот Telegram-аккаунт не подтверждён на ПК.")

    return {
        "telegram_user_id": telegram_user_id,
        "username": str(user_obj.get("username") or ""),
        "first_name": str(user_obj.get("first_name") or ""),
        "device": owner,
        "auth_date": auth_date,
    }
