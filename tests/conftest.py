import pytest

from app.core.database import init_db

# Environment variables that must never leak into a test run. A developer shell
# (or a launcher script) may point these at a live service, which silently
# changes API behaviour: an identity URL disables legacy local auth, so
# unauthenticated tests start returning 403.
LEAKY_ENV_VARS = (
    "PENROSE_DATABASE_URL",
    "PENROSE_IDENTITY_SERVICE_URL",
    "PENROSE_IDENTITY_SERVICE_TOKEN",
    "PENROSE_EMAIL_VERIFICATION_SECRET",
    "PENROSE_DEPLOYMENT_MODE",
    "PENROSE_QR_DEV_ACCESS",
)


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setenv("PENROSE_DATA_DIR", str(root))
    for name in LEAKY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    init_db()
    yield root
