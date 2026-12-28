import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="gmi_test_")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["ADMIN_TOKEN"] = ""
os.environ["LLM_PROVIDER"] = ""        # tests never call a real AI provider
os.environ["AUTOMATION_WORKER"] = "false"   # tests drive the engine themselves
os.environ["STATIC_DIR"] = f"{_tmp}/none"

import pytest
from fastapi.testclient import TestClient

from app.main import app

SAMPLES = Path(__file__).resolve().parents[2] / "sample_data"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def datasets(client):
    d = client.get("/api/datasets").json()
    return {x["name"]: x["id"] for x in d}
