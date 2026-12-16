import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qwen_agent.app.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["QWEN_AGENT_DB_PATH"] = str(tmp_path / "qwen_agent.db")
    os.environ["QWEN_AGENT_PROVIDER_MODE"] = "mock"
    app = create_app()
    return TestClient(app)


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "data": {"status": "ok"},
        "error": None,
    }


def test_model_chat_persists_and_returns_session_id(client: TestClient) -> None:
    payload = {
        "model": "qwen-plus",
        "messages": [
            {"role": "system", "content": "你是一個助理"},
            {"role": "user", "content": "幫我推薦晚餐"},
        ],
    }

    response = client.post("/api/v1/chat/model", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["error"] is None
    assert body["data"]["reply_text"].startswith("[mock:model]")
    assert body["data"]["session_id"]
    assert body["data"]["request_id"].startswith("req_")


def test_agent_chat_reuses_session_and_can_fetch_history(client: TestClient) -> None:
    first = client.post(
        "/api/v1/chat/agent",
        json={
            "app_id": "menu-agent",
            "prompt": "一個人晚餐推薦",
            "user_id": "user-001",
        },
    )
    session_id = first.json()["data"]["session_id"]

    second = client.post(
        "/api/v1/chat/agent",
        json={
            "app_id": "menu-agent",
            "prompt": "不要清淡的",
            "user_id": "user-001",
            "session_id": session_id,
        },
    )

    assert second.status_code == 200

    history = client.get(f"/api/v1/session/{session_id}")

    assert history.status_code == 200
    body = history.json()
    assert body["success"] is True
    assert len(body["data"]["items"]) == 2
    assert all(item["mode"] == "agent" for item in body["data"]["items"])


def test_delete_session_removes_history(client: TestClient) -> None:
    response = client.post(
        "/api/v1/chat/model",
        json={
            "model": "qwen-plus",
            "messages": [{"role": "user", "content": "測試刪除 session"}],
        },
    )
    session_id = response.json()["data"]["session_id"]

    deleted = client.delete(f"/api/v1/session/{session_id}")
    missing = client.get(f"/api/v1/session/{session_id}")

    assert deleted.status_code == 200
    assert deleted.json()["data"] == {"deleted": True, "session_id": session_id}
    assert missing.status_code == 404
    assert missing.json()["success"] is False
