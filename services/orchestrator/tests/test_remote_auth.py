import pytest
from fastapi.testclient import TestClient

from agent_harness.api import create_app
from agent_harness.config import Settings


def test_remote_bind_requires_token(tmp_path):
    with pytest.raises(ValueError, match="HARNESS_API_TOKEN"):
        create_app(Settings(tmp_path, tmp_path / "state", {"HARNESS_BIND_HOST": "0.0.0.0"}))


def test_remote_guard_applies_to_all_requests(tmp_path):
    token = "test-token-" * 4
    settings = Settings(tmp_path, tmp_path / "state", {
        "HARNESS_BIND_HOST": "0.0.0.0", "HARNESS_API_TOKEN": token,
        "HARNESS_ALLOWED_HOSTS": "100.100.100.100",
    })
    with TestClient(create_app(settings), base_url="http://100.100.100.100") as client:
        assert client.get("/health").status_code == 401
        assert client.get("/auth/chatgpt/callback").status_code == 401
        assert client.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/health", headers={"Authorization": "Bearer " + token}).json() == {"status": "ok"}
        assert client.post("/sessions", headers={"Authorization": "Bearer " + token,
                                                "Origin": "https://elsewhere.example"}).status_code == 403


def test_loopback_mode_keeps_existing_behavior(tmp_path):
    settings = Settings(tmp_path, tmp_path / "state", {"HARNESS_API_TOKEN": "unused"})
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/health").status_code == 200
