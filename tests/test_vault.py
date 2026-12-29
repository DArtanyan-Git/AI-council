from __future__ import annotations

import logging

import pytest

keyring = pytest.importorskip("keyring")
from keyring.backend import KeyringBackend  # noqa: E402
from keyring.backends import fail  # noqa: E402

from backend.security import vault  # noqa: E402


class Memory(KeyringBackend):
    priority = 1

    def __init__(self):
        self.data = {}

    def get_password(self, service, name):
        return self.data.get((service, name))

    def set_password(self, service, name, value):
        self.data[service, name] = value

    def delete_password(self, service, name):
        del self.data[service, name]


@pytest.fixture(autouse=True)
def restore():
    previous = keyring.get_keyring()
    yield
    keyring.set_keyring(previous)


def test_roundtrip_and_masking():
    keyring.set_keyring(Memory())
    vault.set_secret("openrouter", "my-odd-secret")
    assert vault.get_secret("openrouter") == "my-odd-secret"
    assert vault.mask("key=my-odd-secret sk-or-v1-0123456789abcdef0123") == "key=••• •••"
    assert vault.delete_secret("openrouter") and not vault.delete_secret("openrouter")


def test_no_silent_plaintext_fallback():
    keyring.set_keyring(fail.Keyring())
    with pytest.raises(vault.VaultUnavailable):
        vault.set_secret("a", "b")


def test_access_log_hides_codes_and_keeps_uvicorn_args():
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1", "GET", "/auth/bootstrap?code=abcdefghijklmnopqrstuvwx", "1.1", 303), None)
    vault.MaskingFilter().filter(record)
    assert "abcdefgh" not in record.getMessage() and record.args[-1] == 303
