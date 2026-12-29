"""Every test gets its own <DATA_DIR> and home folder. The real v1 database and the settings of other apps are never visible to tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import server  # noqa: E402  (needs the path above)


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
