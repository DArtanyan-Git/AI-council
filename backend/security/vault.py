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
# Windows keeps at most 2560 bytes in one record, and an OAuth token can be longer
PART = 600
PARTS = re.compile(r"ai-council-parts:(\d+)")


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


def remember(value: str) -> None:
    """From now on mask() hides this value. Short ones like `1` or `true` are not secrets and occur everywhere."""
    if len(value) >= 8:
        _known.add(value)


def looks_like_key(text: str) -> bool:
    return bool(_KEY_PATTERNS.search(text))


def _part_names(name: str, head: str | None) -> list[str]:
    parts = PARTS.fullmatch(head or "")
    return [f"{name}#{n}" for n in range(int(parts[1]))] if parts else []


def set_secret(name: str, value: str) -> None:
    if not value:
        raise ValueError("Пустой секрет")
    backend = _backend()
    old = _part_names(name, backend.get_password(SERVICE, name))
    pieces = [value[i:i + PART] for i in range(0, len(value), PART)]
    if len(pieces) == 1:
        new = []
        backend.set_password(SERVICE, name, value)
    else:
        new = [f"{name}#{n}" for n in range(len(pieces))]
        for part, piece in zip(new, pieces):
            backend.set_password(SERVICE, part, piece)
        backend.set_password(SERVICE, name, f"ai-council-parts:{len(pieces)}")
    for part in old[len(new):]:
        backend.delete_password(SERVICE, part)
    remember(value)


def get_secret(name: str) -> str | None:
    backend = _backend()
    value = backend.get_password(SERVICE, name)
    if parts := _part_names(name, value):
        pieces = [backend.get_password(SERVICE, part) for part in parts]
        value = None if None in pieces else "".join(pieces)
    if value:
        remember(value)
    return value


def delete_secret(name: str) -> bool:
    backend = _backend()
    head = backend.get_password(SERVICE, name)
    if head is None:
        return False
    for part in [*_part_names(name, head), name]:
        if backend.get_password(SERVICE, part) is not None:
            backend.delete_password(SERVICE, part)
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
