import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_harness.api import create_app
from agent_harness.config import Settings
from agent_harness.notifications import Notifications, adapters
from agent_harness.scheduler import Rule
from agent_harness.swarm import Spec


def spec():
    return {
        "goal": "Inspect project", "headmaster": {"connection": "local"},
        "worker": {"connection": "local"}, "mid": {"connection": "local"},
        "packets": [{"goal": "Inspect", "paths": ["a.py", "b.py"], "criteria": ["Check syntax"]}],
    }


def settings(tmp_path):
    return Settings(tmp_path, tmp_path / "state", {"OLLAMA_MODEL": "offline", "HARNESS_WEBHOOK_TOKEN": "fixture",
                    "HARNESS_SKILLS_DIR": str(Path(__file__).resolve().parents[3] / "skills")})


def test_webhook_receipts_and_approvals_survive_restart(tmp_path):
    config = settings(tmp_path)
    headers = {"Authorization": "Bearer fixture", "Idempotency-Key": "delivery-1"}
    with TestClient(create_app(config), base_url="http://localhost") as client:
        assert not client.get("/persistent").json()["enabled"]
        rule = {"kind": "webhook", "spec": spec()}
        schedule = client.post("/schedules", json=rule).json()["id"]
        path = f"/hooks/{schedule}"
        assert client.post(path, headers=headers).status_code == 409
        client.put("/persistent", json={"enabled": True}).raise_for_status()
        assert client.post(path, headers={"Idempotency-Key": "test"}).status_code == 401
        with ThreadPoolExecutor(max_workers=3) as pool:
            runs = list(pool.map(lambda _: client.post(path, headers=headers).json()["run_id"], range(3)))
        assert len(set(runs)) == 1
        event, = client.get("/notifications").json()
        assert event["state"] == "pending" and event["run_id"] == runs[0]
        client.post(f"/notifications/{event['id']}/read").raise_for_status()
        assert client.get("/notifications", params={"after": event["id"]}).json() == []
    with TestClient(create_app(config), base_url="http://localhost") as client:
        assert client.get("/persistent").json()["enabled"]
        assert client.post(path, headers=headers).json()["run_id"] == runs[0]
        assert client.get("/notifications").json()[0]["read_at"]
        client.post(f"/swarms/{runs[0]}/decision", json={"approve": False}).raise_for_status()
        assert client.get("/notifications").json()[-1]["state"] == "denied"
        client.put(f"/schedules/{schedule}", json={"enabled": False}).raise_for_status()
        assert client.post(path, headers=headers).status_code == 409


def test_utc_cron_heartbeat_and_reconciliation(tmp_path):
    cron = Rule(kind="cron", cron="0 9 * * 1", spec=spec())
    start = int(datetime(2026, 1, 5, 8, tzinfo=UTC).timestamp())
    assert cron.next_after(start) == start + 3600
    with pytest.raises(ValueError):
        Rule(kind="cron", cron="invalid", spec=spec())
    with pytest.raises(ValueError):
        Rule(kind="heartbeat", seconds=10, spec={**spec(), "full_autonomy": True, "warning_acknowledged": True})
    app = create_app(settings(tmp_path))
    with TestClient(app, base_url="http://localhost"):
        runner = app.state.scheduler
        schedule_id = runner.add(Rule(kind="heartbeat", seconds=60, spec=spec()))
        runner.mode(True)
        with runner.db.connection() as conn:
            conn.execute("UPDATE schedule_rules SET next_at=1")
        runner.tick()
        assert runner.schedules()[0]["next_at"] > int(time.time())
        assert runner.mode()["heartbeat_at"]
        assert runner.fire(schedule_id, int(time.time()) + 120) is None
        event, = app.state.notifications.list_after(0)
        with runner.swarms.execution_lock(event["run_id"]):
            with runner.db.connection() as conn:
                conn.execute("UPDATE swarm_runs SET state='running'")
            runner.reconcile()
            assert runner.swarms.get(event["run_id"])["state"] == "running"
        runner.reconcile()
        assert runner.swarms.get(event["run_id"])["state"] == "interrupted"


def test_approved_schedule_runs_in_background(tmp_path):
    app = create_app(settings(tmp_path))
    with TestClient(app, base_url="http://localhost"):
        runner = app.state.scheduler
        runner.mode(True)
        schedule = runner.add(Rule(kind="webhook", spec=spec()))
        run = runner.fire(schedule, int(time.time()), "one")
        runner.dispatch()
        assert runner.swarms.get(run)["state"] == "pending"
        runner.swarms.decide(run, True)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and runner.swarms.get(run)["state"] in ("ready", "running"):
            time.sleep(.1)
        # A non-repository workspace must fail before contacting a model.
        assert runner.swarms.get(run)["state"] == "failed"
        assert [event["state"] for event in app.state.notifications.list_after(0)] == [
            "pending", "ready", "running", "failed",
        ]


def test_adapters_and_failed_delivery_are_isolated(tmp_path, monkeypatch):
    sent = {}

    def post(request):
        sent[request.url.host] = json.loads(request.content)
        return httpx.Response(503 if request.url.host == "slack.example" else 200)

    class Mail:
        def __init__(self, host, port, **kwargs):
            assert host == "mail.example" and port == 465

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def send_message(self, message):
            sent["mail"] = message.get_content()

    monkeypatch.setattr("smtplib.SMTP_SSL", Mail)
    options = {
        "HARNESS_SLACK_URL": "https://slack.example/", "HARNESS_DISCORD_URL": "https://discord.example/",
        "HARNESS_NOTIFY_URL": "https://notify.example/", "HARNESS_TELEGRAM_TOKEN": "fixture",
        "HARNESS_TELEGRAM_CHAT": "1", "HARNESS_SMTP_HOST": "mail.example",
        "HARNESS_EMAIL_FROM": "from@example.org", "HARNESS_EMAIL_TO": "to@example.org",
    }
    app = create_app(settings(tmp_path))
    with TestClient(app, base_url="http://localhost"):
        app.state.swarms.submit(Spec.model_validate(spec()))
    with httpx.Client(transport=httpx.MockTransport(post)) as http:
        bus = Notifications(app.state.swarms.db, app.state.swarms.scope, adapters(http, options))
        with bus.db.connection() as conn:
            conn.execute("UPDATE notifications SET delivery=NULL")
        bus.deliver()
        assert sent["api.telegram.org"]["chat_id"] == "1"
        assert sent["discord.example"]["content"] == sent["notify.example"]["text"]
        assert "pending" in sent["mail"]
        assert bus.list_after(0)[0]["delivery"] == {
            "webhook": "sent", "slack": "failed", "discord": "sent", "telegram": "sent", "email": "sent",
        }
        sent.clear()
        bus.deliver()
        assert not sent


def test_on_demand_skills_and_real_stdio_discovery(tmp_path):
    config = settings(tmp_path)
    catalog = tmp_path / "servers.json"
    config.options["HARNESS_MCP_FILE"] = str(catalog)
    code = """from mcp.server.fastmcp import FastMCP
server = FastMCP('test')
@server.tool()
def check_status(path: str) -> str:
    raise RuntimeError('discovery must never invoke tools')
server.run()
"""
    catalog.write_text(json.dumps({"local": {"command": sys.executable, "args": ["-c", code]}}))
    with TestClient(create_app(config), base_url="http://localhost") as client:
        assert "review-diff" in client.get("/skills").json()
        assert client.get("/skills/bad.txt").status_code == 404
        request = spec()
        request["worker"]["skill"] = "review-diff"
        run = client.post("/swarms", json=request).json()
        assert run["action"]["skills"] == {"review-diff": client.get("/skills/review-diff").json()["instructions"]}
        body = {"server": "local", "query": "status"}
        assert client.post("/tool_search", json=body).status_code == 403
        result = client.post("/tool_search", json={**body, "approve_launch": True})
        assert result.status_code == 200, result.text
        tool, = result.json()
        assert tool["name"] == "check_status" and "path" in tool["inputSchema"]["required"]
