import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SAMPLES = ROOT / "sample_docs"


@pytest.fixture(scope="session")
def tmp_env():
    d = tempfile.mkdtemp(prefix="carechain_test_")
    os.environ["CARECHAIN_DATABASE_URL"] = f"sqlite:///{d}/test.db"
    os.environ["CARECHAIN_STORAGE_DIR"] = f"{d}/storage"
    os.environ["CARECHAIN_AUTH_BACKEND"] = "local"
    os.environ["CARECHAIN_JWT_SECRET"] = "test-secret-not-for-production-0123456789"
    os.environ["CARECHAIN_BOOTSTRAP_ADMIN_EMAIL"] = "admin@example.org"
    os.environ["CARECHAIN_BOOTSTRAP_ADMIN_PASSWORD"] = "AdminPass12345"
    from app.config import get_settings
    get_settings.cache_clear()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(scope="session")
def client(tmp_env):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def sample(name):
    return SAMPLES / name
