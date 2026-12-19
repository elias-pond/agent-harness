from fastapi.testclient import TestClient

from agent_harness.api import create_app
from agent_harness.config import Settings


def test_local_api_persists_sessions_and_memory(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Run pytest.", encoding="utf-8")
    settings = Settings(tmp_path, tmp_path / "state")
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/health").json() == {"status": "ok"}
        created = client.post("/sessions")
        assert created.status_code == 201
        base = f"/sessions/{created.json()['session_id']}/branches"
        result = client.post(f"{base}/main/messages", json={"role": "user", "content": "Build the app"})
        assert result.status_code == 201
        head = result.json()["event_id"]
        assert client.post(base, json={"branch": "experiment"}).json() == {"head": head}
        assert client.post(base, json={"branch": "experiment"}).status_code == 409
        assert client.post(f"{base}/main/rewind", json={"to": None}).status_code == 204
        assert client.post("/memory", json={"title": "Build", "body": "Use Python"}).status_code == 201
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get(base).json() == {"main": None, "experiment": head}
        assert client.get(f"{base}/experiment/context").json()["messages"] == [
            {"role": "user", "content": "Build the app"},
        ]
        assert client.get(f"{base}/missing/context").status_code == 404
        assert client.get("/memory", params={"q": "python"}).json()[0]["title"] == "Build"
        assert client.get("/memory/notes").json() == {"AGENTS.md": "Run pytest."}


def test_local_api_checks_host_origin_and_input(tmp_path):
    with TestClient(create_app(Settings(tmp_path, tmp_path / "state")), base_url="http://localhost") as client:
        assert client.get("/health", headers={"host": "external.example"}).status_code == 400
        assert client.post("/sessions", headers={"origin": "http://localhost:3000"}).status_code == 403
        assert client.post("/sessions", headers={"sec-fetch-site": "cross-site"}).status_code == 403
        assert client.post("/sessions", headers={"origin": "http://localhost"}).status_code == 201
        assert client.get("/sessions/bad-id/branches").status_code == 422
        assert client.get(f"/sessions/{'0' * 32}/branches").status_code == 404
        assert client.post("/memory", json={"title": "", "body": "test"}).status_code == 422


def test_env_paths_resolve_from_launch_directory(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "HARNESS_WORKSPACE_ROOT=example\nHARNESS_DATA_DIR=cache\n", encoding="utf-8",
    )
    monkeypatch.delenv("HARNESS_WORKSPACE_ROOT", raising=False)
    monkeypatch.setenv("HARNESS_DATA_DIR", "override")
    assert Settings.from_root(tmp_path) == Settings(tmp_path / "example", tmp_path / "override")
