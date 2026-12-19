import json
import os
from threading import Barrier

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agent_harness.api import create_app
from agent_harness.config import Settings
from agent_harness.sandbox import ExecutionError, git
from agent_harness.swarm import Coordinator, Spec


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Harness test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "README.md").write_text("base\n")
    git(root, "add", "README.md")
    git(root, "commit", "-m", "base")
    return root


def spec():
    return {
        "goal": "Create files",
        "packets": [{"goal": "Implement", "paths": ["a.py", "b.py", "c.py", "d.py"], "criteria": ["Valid Python"]}],
        "headmaster": {"connection": "local", "thinking": "high"},
        "worker": {"connection": "local"}, "mid": {"connection": "local"},
        "dynamic": True,
    }


def plan():
    return {"workers": [{"goal": "A", "paths": ["a.py", "b.py"]}, {"goal": "C", "paths": ["c.py", "d.py"]}]}


def test_approval_and_resume(project, tmp_path):
    calls = []

    def provider(request):
        body = json.loads(request.content)
        data = json.loads(body["messages"][1]["content"])
        calls.append(data)
        if "packets" in data:
            if len(calls) == 1:
                return httpx.Response(429, headers={"retry-after": "60"}, json={"error": {}})
            response = plan()
        else:
            target = data["packet"]["paths"][0]
            response = {"files": {target: "value = 1\n"}}
        return httpx.Response(200, json={"message": {"content": json.dumps(response)},
                                        "prompt_eval_count": 100, "eval_count": 20})

    settings = Settings(project, tmp_path / "state", {"OLLAMA_MODEL": "model"})
    app = create_app(settings, transport=httpx.MockTransport(provider))
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/swarms", json={**spec(), "full_autonomy": True}).status_code == 422
        automatic = client.post("/swarms", json={**spec(), "full_autonomy": True, "warning_acknowledged": True})
        assert automatic.json()["state"] == "ready"
        denied = "/swarms/" + client.post("/swarms", json=spec()).json()["id"]
        assert client.post(denied + "/decision", json={"approve": False}).json()["state"] == "denied"
        assert client.post(denied + "/decision", json={"approve": True}).status_code == 409
        assert client.post(denied + "/run").status_code == 409
        run = client.post("/swarms", json=spec()).json()
        path = "/swarms/" + run["id"]
        assert client.post(path + "/run").status_code == 409 and not calls
        client.post(path + "/decision", json={"approve": True}).raise_for_status()
        paused = client.post(path + "/run").json()
        assert paused["state"] == "paused"
    with TestClient(app, base_url="http://localhost") as client:
        with app.state.inference.db.connection() as conn:
            conn.execute("UPDATE inference_jobs SET retry_at=0")
        app.state.inference.run_due()
        result = client.post(path + "/run").json()
        assert result["state"] == "blocked", result
        assert len(result["result"]["cards"]) == 2
        assert len(calls) == 4
        assert client.post(path + "/run").status_code == 409
        assert not (project / "a.py").exists()
        assert git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
        assert git(project, "show", f"harness/{run['id']}/worker-0:a.py") == "value = 1"


def test_scope_and_dynamic_toggle(project):
    data = spec()
    for invalid in ("../bad", "a.py", ".git/../config", "C:/secret"):
        with pytest.raises(ValidationError):
            Spec.model_validate({**data, "packets": [{**data["packets"][0], "paths": ["a.py", invalid]}]})
    data["dynamic"] = False
    coordinator = Coordinator(project, "HEAD", "test", Spec.model_validate(data), lambda *_: json.dumps(plan()), None)
    with pytest.raises(ExecutionError, match="packet boundary"):
        coordinator.plan({})


def test_parallel_worktrees_and_escalation(project):
    barrier = Barrier(2)

    def ask(step, role, payload, *args):
        if step == "plan":
            return json.dumps(plan())
        if step.endswith("/0"):
            barrier.wait(timeout=10)
        if step.startswith("worker-0") and not step.endswith("/4"):
            return json.dumps({"files": {"c.py": "scope violation"}})
        return json.dumps({"files": {payload["packet"]["paths"][0]: "value = 1\n"}})

    result = Coordinator(project, git(project, "rev-parse", "HEAD"), "parallel",
                         Spec.model_validate(spec()), ask, None).execute()
    assert result["cards"][0].tiers == ["worker", "worker", "mid", "mid", "headmaster"]
    assert result["cards"][1].tiers == ["worker"]
    assert git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert git(project, "status", "--short") == ""


def test_exhaustion_does_not_publish(project):
    data = spec()
    data["packets"][0]["steps"] = 2

    def ask(step, *_):
        return json.dumps(plan()) if step == "plan" else "invalid"

    result = Coordinator(project, git(project, "rev-parse", "HEAD"), "limited",
                         Spec.model_validate(data), ask, None).execute()
    assert all(card.tiers == ["worker", "worker"] and card.blockers for card in result["cards"])
    assert "branch" not in result
    assert not git(project, "branch", "--list", "harness/*")


@pytest.mark.skipif(not os.getenv("HARNESS_TEST_DOCKER"), reason="requires locally built sandbox image")
def test_docker_review_and_merge(project):
    data = spec()
    data["test"] = ["python", "-c", "import os,pathlib; assert os.getuid()==10001; "
                    "assert os.statvfs('.').f_flag & os.ST_RDONLY; "
                    "assert all(p.read_text().strip()=='value = 1' for p in pathlib.Path('.').glob('*.py'))"]

    def ask(step, role, payload, *args):
        if step == "plan":
            return json.dumps(plan())
        if step == "review":
            assert "a.py" in payload["diff"] and "c.py" in payload["diff"]
            return json.dumps({"accept": True, "reason": "Reviewed both files."})
        content = "value = 0\n" if step in ("worker-0/0", "worker-0/1") else "value = 1\n"
        return json.dumps({"files": {payload["packet"]["paths"][0]: content}})

    result = Coordinator(project, git(project, "rev-parse", "HEAD"), "docker",
                         Spec.model_validate(data), ask, os.getenv("HARNESS_DOCKER_WSL")).execute()
    assert result["cards"][0].tiers == ["worker", "worker", "mid"], result
    assert result["branch"] == "harness/docker"
    assert git(project, "show", "harness/docker:a.py") == "value = 1"
    assert git(project, "show", "harness/docker:c.py") == "value = 1"
    assert git(project, "status", "--short") == ""
