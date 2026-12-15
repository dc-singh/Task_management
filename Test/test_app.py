import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


_TEST_SETTINGS = {
    "DB_CONNECTION": "sqlite://",
    "SECRET_KEY": "test-secret-key-for-tests-only-32-bytes",
    "ALGORITHM": "HS256",
    "EXP_TIME": "30",
}
_ORIGINAL_SETTINGS = {
    key: os.environ.get(key)
    for key in _TEST_SETTINGS
}
os.environ.update(_TEST_SETTINGS)

from main import app
from src.utils.db import Base, get_db

for _key, _value in _ORIGINAL_SETTINGS.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value


def _register_and_login(client: TestClient) -> str:
    response = client.post(
        "/user/register",
        json={
            "name": "Test User",
            "username": "test-user",
            "password": "test-password",
            "email": "test@example.com",
        },
    )
    assert response.status_code == 201
    assert response.json()["username"] == "test-user"

    response = client.post(
        "/user/login",
        json={"username": "test-user", "password": "test-password"},
    )
    assert response.status_code == 200
    return response.json()["token"]


def test_root_and_openapi_endpoints_are_available(client: TestClient) -> None:
    assert client.get("/").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_task_crud_flow_after_login(client: TestClient) -> None:
    token = _register_and_login(client)
    headers = {"Authorization": f"Bearer {token}"}
    task = {
        "title": "First task",
        "description": "Check the task lifecycle",
        "is_completed": False,
    }

    response = client.post("/tasks/create", json=task, headers=headers)
    assert response.status_code == 201
    created_task = response.json()
    assert created_task["title"] == task["title"]
    task_id = created_task["id"]

    response = client.get("/tasks/all_tasks", headers=headers)
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["data"]] == [task_id]

    response = client.get(f"/tasks/one_task/{task_id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["Data"]["title"] == task["title"]

    updated_task = {
        "title": "Updated task",
        "description": task["description"],
        "is_completed": True,
    }
    response = client.put(
        f"/tasks/update_task/{task_id}",
        json=updated_task,
        headers=headers,
    )
    assert response.status_code == 202
    assert response.json()["Data"]["title"] == updated_task["title"]

    response = client.delete(f"/tasks/delete_task/{task_id}", headers=headers)
    assert response.status_code == 204
    assert client.get(
        f"/tasks/one_task/{task_id}",
        headers=headers,
    ).status_code == 404


def test_task_routes_reject_requests_without_authentication(
    client: TestClient,
) -> None:
    response = client.get("/tasks/all_tasks")

    assert response.status_code == 401


@pytest.fixture
def client() -> Iterator[TestClient]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db() -> Iterator[Session]:
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
