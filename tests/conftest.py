import pytest

from app.core.database import init_db


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setenv("PENROSE_DATA_DIR", str(root))
    # Never let a developer's PostgreSQL URL redirect the test suite.
    monkeypatch.delenv("PENROSE_DATABASE_URL", raising=False)
    init_db()
    yield root
