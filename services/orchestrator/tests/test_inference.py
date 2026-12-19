import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from agent_harness.api import create_app
from agent_harness.config import Settings
from agent_harness.context import Message
from agent_harness.models import Budget, Generation


def settings_for(tmp_path):
    catalog = tmp_path / "models.json"
    catalog.write_text(json.dumps({
        "cloud": {"provider": "openrouter", "model": "vendor/model", "input_bound": 50,
                  "input_price": 2, "output_price": 4, "gauge_5h_tokens": 100},
        "plan": {"provider": "chatgpt", "model": "model", "input_bound": 50},
        "local": {"provider": "ollama", "model": "local", "input_bound": 50},
    }), encoding="utf-8")
    return Settings(tmp_path, tmp_path / "state", {
        "HARNESS_MODELS_FILE": str(catalog),
        "HARNESS_CREDENTIAL_KEY": Fernet.generate_key().decode(),
        "OPENROUTER_API_KEY": "test-key",
    })


def create_job(client, connection, *, tokens=100, usd_micros=500):
    agent = client.post("/inference/agents", json={"name": "Agent"}).json()["agent_id"]
    task = client.post("/inference/tasks", json={
        "agent_id": agent, "goal": "Build", "budget": {"tokens": tokens, "usd_micros": usd_micros},
    }).json()["task_id"]
    job = client.post("/inference/jobs", json={
        "task_id": task, "connection": connection, "request": {
            "messages": [{"role": "user", "content": "Hello"}], "max_output_tokens": 16,
        },
    }).json()["id"]
    return f"/inference/jobs/{job}"


def test_rate_limit_pause_persists_and_switches(tmp_path):
    routes = []

    def handle(request):
        routes.append(request.url.path)
        if request.url.path == "/api/v1/chat/completions":
            return httpx.Response(429, headers={
                "retry-after": "61", "x-ratelimit-limit-requests": "5", "x-ratelimit-remaining-requests": "0",
                "x-ratelimit-reset-requests": "1m1s",
            }, json={"error": {"code": 429}})
        assert request.url.path == "/api/chat"
        return httpx.Response(200, json={"message": {"content": "local ok"}, "prompt_eval_count": 10, "eval_count": 2})

    settings = settings_for(tmp_path)
    transport = httpx.MockTransport(handle)
    with TestClient(create_app(settings, transport=transport), base_url="http://localhost") as client:
        path = create_job(client, "cloud")
        assert client.post(f"{path}/run", json={}).json()["reason"] == "external_approval_required"
        assert routes == []
        paused = client.post(f"{path}/run", json={"approve_external": True}).json()
        assert paused["reason"] == "provider_rate_limit" and paused["retry_at"] >= int(time.time()) + 59
        assert paused["alternatives"] == ["local"]
        assert client.get("/usage/cloud").json()["provider_rate_limits"][0]["source"] == "live"
    with TestClient(create_app(settings, transport=transport), base_url="http://localhost") as client:
        assert client.get(path).json()["retry_at"] == paused["retry_at"]
        assert client.post(f"{path}/run", json={}).json()["state"] == "paused"
        assert routes == ["/api/v1/chat/completions"]
        result = client.post(f"{path}/run", json={"connection": "local"}).json()
        assert result["state"] == "completed" and result["completion"]["text"] == "local ok"
        usage = client.get("/usage/local").json()["windows"]
        assert [(row["source"], row["window"], row["used_tokens"]) for row in usage] == [
            ("local estimate", "5h", 12), ("local estimate", "7d", 12),
        ]


def test_caps_fail_closed_and_openrouter_week_is_explicit(tmp_path):
    def handle(request):
        assert request.url.path == "/api/v1/key"
        return httpx.Response(200, json={"data": {"limit_reset": "weekly", "limit": 2.5, "limit_remaining": 1.75}})

    app = create_app(settings_for(tmp_path), transport=httpx.MockTransport(handle))
    with TestClient(app, base_url="http://localhost") as client:
        paths = [
            (create_job(client, "plan"), "provider_cannot_enforce_caps"),
            (create_job(client, "cloud", tokens=60), "task_token_cap"),
            (create_job(client, "cloud", usd_micros=90), "task_cost_cap"),
        ]
        for path, reason in paths:
            assert client.post(f"{path}/run", json={"approve_external": True}).json()["reason"] == reason
        assert client.post("/usage/cloud").json()["provider_week"] == {
            "source": "live", "window": "7d", "basis": "provider_week",
            "used_usd_micros": 750_000, "limit_usd_micros": 2_500_000,
        }


def test_agent_reservation_is_shared_across_tasks(tmp_path):
    started, release = Event(), Event()

    def handle(request):
        started.set()
        assert release.wait(5)
        return httpx.Response(200, json={"message": {"content": "ok"}, "prompt_eval_count": 49, "eval_count": 16})

    app = create_app(settings_for(tmp_path), transport=httpx.MockTransport(handle))
    with TestClient(app, base_url="http://localhost"):
        service = app.state.inference
        agent = service.create_agent("Agent", Budget(tokens=90, usd_micros=0))
        tasks = [service.create_task(agent, str(i), Budget()) for i in range(2)]
        request = Generation(messages=[Message(role="user", content="Hello")], max_output_tokens=16)
        one, two = [service.create_job(task, "local", request) for task in tasks]
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(service.run, one)
            try:
                assert started.wait(5)
                assert service.run(two).reason == "agent_token_cap"
            finally:
                release.set()
            assert first.result().state == "completed"
        assert service.run(two).reason == "agent_token_cap"


def test_due_retry_replays_persisted_work_and_uncertain_attempts_are_charged(tmp_path):
    requests = 0

    def handle(request):
        nonlocal requests
        requests += 1
        if requests == 1:
            return httpx.Response(429, headers={"retry-after": "2"}, json={"error": {}})
        if requests == 3:
            raise httpx.ReadTimeout("response lost")
        return httpx.Response(200, json={"message": {"content": "ok"}, "prompt_eval_count": 5, "eval_count": 2})

    settings = settings_for(tmp_path)
    transport = httpx.MockTransport(handle)
    one = create_app(settings, transport=transport)
    with TestClient(one, base_url="http://localhost") as client:
        path = create_job(client, "local")
        assert client.post(f"{path}/run", json={}).json()["state"] == "paused"
    two = create_app(settings, transport=transport)
    with TestClient(two, base_url="http://localhost") as client:
        with two.state.inference.db.connection() as conn:
            conn.execute("UPDATE inference_jobs SET retry_at=0 WHERE id=?", (path.rsplit("/", 1)[1],))
        two.state.inference.run_due()
        assert client.get(path).json()["state"] == "completed"
        uncertain = create_job(client, "local")
        assert client.post(f"{uncertain}/run", json={}).json()["state"] == "uncertain"
        assert client.post(f"{uncertain}/run", json={}).status_code == 409
        assert client.get("/usage/local").json()["windows"][0]["used_tokens"] == 73
