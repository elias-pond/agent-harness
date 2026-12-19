import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_harness.api import create_app
from agent_harness.config import Settings
from agent_harness.context import Message
from agent_harness.desktop_api import Preview, events
from agent_harness.models import Budget, Generation
from test_background import spec


def app_for(path, transport=None):
    return create_app(Settings(path, path / "state", {
        "OLLAMA_MODEL": "offline", "HARNESS_SKILLS_DIR": str(path / "skills"),
    }), transport=transport)


def test_desktop_profiles_caps_and_skill_creation(tmp_path):
    with TestClient(app_for(tmp_path), base_url="http://localhost") as client:
        profile = {"connection": "local", "thinking": "minimal", "instructions": "Review logs."}
        agent = client.post("/inference/agents", json={"name": "Review bot", "profile": profile}).json()["agent_id"]
        assert client.put(f"/inference/agents/{agent}/profile", json={**profile, "thinking": "xhigh"}).status_code == 204
        task = client.post("/inference/tasks", json={"agent_id": agent, "goal": "Summarize errors"}).json()["task_id"]
        budget = {"tokens": 20000, "usd_micros": 0}
        assert client.put(f"/inference/tasks/{task}/budget", json=budget).status_code == 204
        snapshot = client.get("/console/snapshot").raise_for_status().json()
        assert snapshot["agents"][0]["profile"]["thinking"] == "xhigh"
        assert snapshot["tasks"][0]["budget"] == budget
        skill = {"name": "review", "instructions": "Check the output against the brief."}
        assert client.post("/skills", json=skill).status_code == 201
        assert client.post("/skills", json=skill).status_code == 409
        assert client.get("/skills/review").json() == skill
        assert client.post("/console/preview").status_code == 409


def test_panic_fences_inflight_job_and_stream_replays_after_cursor(tmp_path):
    entered, release = Event(), Event()

    def provider(_request):
        entered.set()
        assert release.wait(10)
        return httpx.Response(200, json={
            "message": {"content": "Model reply"}, "prompt_eval_count": 5, "eval_count": 3,
        })

    app = app_for(tmp_path, httpx.MockTransport(provider))
    with TestClient(app, base_url="http://localhost") as client, ThreadPoolExecutor() as pool:
        client.put("/persistent", json={"enabled": True}).raise_for_status()
        run = client.post("/swarms", json=spec()).raise_for_status().json()["id"]
        cursor = client.get("/notifications").json()[0]["id"]
        agent = app.state.inference.create_agent("Bot", Budget())
        task = app.state.inference.create_task(agent, "Goal", Budget())
        job = app.state.inference.create_job(task, "local", Generation(messages=[Message(role="user", content="Goal")]))
        future = pool.submit(app.state.inference.run, job)
        try:
            assert entered.wait(5)
            assert client.post("/console/panic", headers={"Origin": "https://other.example"}).status_code == 403
            assert client.post("/console/panic").json() == {"runs": 1, "jobs": 1, "teardown_failures": 0}
            assert client.get("/swarms/" + run).json()["state"] == "cancelled"
            assert client.post(f"/swarms/{run}/decision", json={"approve": True}).status_code == 409
            assert not client.get("/persistent").json()["enabled"]
        finally:
            release.set()
        assert future.result().state == "cancelled"
        assert client.get("/usage/local").json()["windows"][0]["used_tokens"] == 8

        class StreamRequest:
            headers = {"last-event-id": str(cursor)}
            async def is_disconnected(self):
                return False

        request = StreamRequest()
        request.app = app

        async def first_events():
            response = await events(request, 0)
            stream = response.body_iterator
            try:
                return await anext(stream), await anext(stream)
            finally:
                await stream.aclose()

        notice, snapshot = asyncio.run(first_events())
        assert notice.startswith(f"id: {cursor + 1}\nevent: notification\n")
        assert '"state": "cancelled"' in notice
        assert snapshot.startswith("event: snapshot\n")


def test_docker_preview_serves_static_site_and_tears_down(tmp_path):
    if os.getenv("HARNESS_TEST_DOCKER") != "1":
        pytest.skip("Docker integration is opt-in")
    (tmp_path / "index.html").write_text("desktop preview", encoding="utf-8")
    preview = Preview(str(tmp_path), os.getenv("HARNESS_DOCKER_WSL"))
    try:
        url = preview.start()["url"]
        assert url.startswith("http://127.0.0.1:")
        with httpx.Client(timeout=2, trust_env=False) as client:
            for _ in range(20):
                try:
                    response = client.get(url)
                    break
                except httpx.TransportError:
                    time.sleep(0.25)
            else:
                pytest.fail("The loopback port did not serve the preview.")
            assert response.raise_for_status().text == "desktop preview"
    finally:
        assert preview.stop()["url"] is None
