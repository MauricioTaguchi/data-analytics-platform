import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url


# Never reset the application database inherited from a developer's shell.
_scratch = TemporaryDirectory(prefix="dataflow-tests-")
_explicit = os.environ.get("DATAFLOW_TEST_DATABASE_URL")
if _explicit:
    _candidate = make_url(_explicit)
    if not (
        _candidate.get_backend_name() == "postgresql"
        and _candidate.host in {"localhost", "127.0.0.1", "::1"}
        and _candidate.database == "analytics_test"
        and not _candidate.query
    ):
        raise pytest.UsageError("Use a disposable local PostgreSQL analytics_test database.")
    _target = _explicit
else:
    _target = "sqlite:///" + (Path(_scratch.name) / "suite.sqlite").as_posix()

os.environ["DATABASE_URL"] = _target
os.environ["SECRET_KEY"] = secrets.token_urlsafe(32)
os.environ["CELERY_EAGER"] = "true"
os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault("AUTH_RATE_LIMIT_MAX_ATTEMPTS", "1000")
os.environ.setdefault("UPLOAD_RATE_LIMIT_MAX_ATTEMPTS", "1000")


def _load_application():
    # The engine reads its configuration once, when first imported.
    from app.db.base import Base
    from app.db.session import engine
    from app.main import app

    return app, engine, Base


app, engine, Base = _load_application()


def pytest_unconfigure(config):
    engine.dispose()
    _scratch.cleanup()


@pytest.fixture(autouse=True)
def reset_database():
    if engine.url != make_url(_target):
        raise pytest.UsageError("Refusing to reset a database outside the test session.")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield

@pytest.fixture
def client():
    return TestClient(app)

@pytest.fixture
def auth_headers(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Mauricio",
            "email": "mauricio@example.com",
            "password": "password12345",
        },
    )
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def wait_for_job(client, headers, task_id):
    response = client.get(f"/api/v1/datasets/jobs/{task_id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "SUCCESS"
    return response.json().get("result") or {}
