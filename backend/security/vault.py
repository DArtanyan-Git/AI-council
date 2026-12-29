"""Secrets live in the OS credential store through `keyring`, never in council.db or JSON files (SPEC §7.1.4)."""

from __future__ import annotations

import logging
import re
from typing import Any

SERVICE = "AI Council"

# Known key formats, as a safety net for secrets that did not come from the vault.
_KEY_PATTERNS = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{30,}|gsk_[A-Za-z0-9]{20,}|tvly-[A-Za-z0-9-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}|\b\d{8,10}:[A-Za-z0-9_-]{35}\b"
    r"|(?<=[Bb]earer )[A-Za-z0-9._~+/=-]{16,}|(?<=code=)[A-Za-z0-9_-]{16,}"
)
_known: set[str] = set()


class VaultUnavailable(RuntimeError):
    pass


def _backend() -> Any:
    try:
        import keyring
        from keyring.backends import fail
    except ImportError as exc:
        raise VaultUnavailable("Не установлен пакет keyring: выполните `pip install keyring`.") from exc
    # Never fall back to plaintext storage: without a system store, refuse to save.
    if isinstance(keyring.get_keyring(), fail.Keyring) or "plaintext" in type(keyring.get_keyring()).__name__.lower():
        raise VaultUnavailable("Системное хранилище ключей недоступно на этом компьютере.")
    return keyring


def set_secret(name: str, value: str) -> None:
    if not value:
        raise ValueError("Пустой секрет")
    _backend().set_password(SERVICE, name, value)
    _known.add(value)


def get_secret(name: str) -> str | None:
    value = _backend().get_password(SERVICE, name)
    if value:
        _known.add(value)
    return value


def delete_secret(name: str) -> bool:
    backend = _backend()
    if backend.get_password(SERVICE, name) is None:
        return False
    backend.delete_password(SERVICE, name)
    return True


def mask(text: str) -> str:
    """Hide every secret this process has handled, plus anything that looks like a key."""
    for value in sorted(_known, key=len, reverse=True):
        text = text.replace(value, "•••")
    return _KEY_PATTERNS.sub("•••", text)


class MaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Mask arguments in place: uvicorn's access formatter unpacks record.args itself
        record.msg = mask(str(record.msg))
        if isinstance(record.args, tuple):
            record.args = tuple(mask(a) if isinstance(a, str) else a for a in record.args)
        return True
