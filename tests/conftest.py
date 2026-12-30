"""Every test gets its own <DATA_DIR> and home folder. The real v1 database and the settings of other apps are never visible to tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend
import keyring

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import server  # noqa: E402  (needs the path above)


class _MemoryKeyring(KeyringBackend):
    """In-memory keyring so tests never touch the OS Credential Manager or hang on a locked macOS Keychain."""

    priority = 1

    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.data.pop((service, username), None)


@pytest.fixture(autouse=True)
def isolated_keyring():
    previous = keyring.get_keyring()
    keyring.set_keyring(_MemoryKeyring())
    try:
        yield
    finally:
        keyring.set_keyring(previous)


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    data = tmp_path / "data_dir"
    data.mkdir()
    monkeypatch.setenv("AI_COUNCIL_DATA_DIR", str(data))
    monkeypatch.setenv("AI_COUNCIL_LEGACY_DIR", str(tmp_path / "no_legacy"))
    home = tmp_path / "home"
    for name, folder in {"USERPROFILE": home, "HOME": home, "APPDATA": home / "Roaming", "LOCALAPPDATA": home / "Local"}.items():
        folder.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(folder))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("AI_COUNCIL_NO_HANDS", "1")  # a test never touches the windows and the sound of this computer
    return data


@pytest.fixture
def anon():
    with TestClient(server.app, base_url="http://127.0.0.1:4317", follow_redirects=False) as client:
        yield client


@pytest.fixture
def bearer():
    return {"Authorization": f"Bearer {server.auth.master_token}"}


@pytest.fixture
def user(anon, bearer):
    code = anon.post("/api/auth/bootstrap-code", headers=bearer).json()["code"]
    assert anon.get(f"/auth/bootstrap?code={code}").status_code == 303
    return anon
