import pytest

from app.core.database import init_db


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setenv("PENROSE_DATA_DIR", str(root))
    init_db()
    yield root
