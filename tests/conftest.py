"""Every test gets its own <DATA_DIR>. The real v1 database is never visible to tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    data = tmp_path / "data_dir"
    data.mkdir()
    monkeypatch.setenv("AI_COUNCIL_DATA_DIR", str(data))
    monkeypatch.setenv("AI_COUNCIL_LEGACY_DIR", str(tmp_path / "no_legacy"))
    return data
