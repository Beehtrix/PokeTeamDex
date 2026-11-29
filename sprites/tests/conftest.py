import os
import tempfile

import pytest
from fastapi.testclient import TestClient

# app.main builds a module-level app at import time; point its default data
# dir somewhere writable before any test imports it.
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sprites-test-"))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path, public_base_url="https://sprites.example.test")


@pytest.fixture
def client(settings) -> TestClient:
    return TestClient(create_app(settings))
