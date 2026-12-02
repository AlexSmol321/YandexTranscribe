import os
import tempfile
from pathlib import Path

# окружение должно быть задано до импорта приложения
_TEST_DATA = Path(tempfile.mkdtemp(prefix="transcribe-test-"))
os.environ["DATA_DIR"] = str(_TEST_DATA)
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest"
os.environ["ADMIN_LOGIN"] = "demo"
os.environ["ADMIN_PASSWORD"] = "demo2026"
os.environ.setdefault("FFMPEG_BIN", "ffmpeg")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
