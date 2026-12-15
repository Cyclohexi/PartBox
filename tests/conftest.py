"""pytest 共享 Fixture：隔离临时 SQLite 数据库与 FastAPI TestClient。"""

from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_partbox.db"
    monkeypatch.setenv("PARTBOX_DB_PATH", str(db_file))
    monkeypatch.setenv("PARTBOX_TEST_TRUST_ACTOR", "1")
    from backend.main import app

    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_partbox_auth.db"
    monkeypatch.setenv("PARTBOX_DB_PATH", str(db_file))
    monkeypatch.delenv("PARTBOX_TEST_TRUST_ACTOR", raising=False)
    from backend.main import app

    with TestClient(app) as tc:
        yield tc
