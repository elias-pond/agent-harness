"""Single-process loopback desktop controls and notification replay."""

import asyncio
import json
import re
import subprocess
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/console")


class Preview:
    def __init__(self, directory: str | None, distro: str | None):
        self.directory = Path(directory).resolve() if directory else None
        self.prefix = ["wsl.exe", "-d", distro, "--exec"] if distro else []
        self.name = f"harness-preview-{uuid4().hex}"
        self.url = None
        self.lock = Lock()

    def docker(self, *args):
        return subprocess.run([*self.prefix, "docker", *args], check=True,
                              text=True, capture_output=True, timeout=45).stdout.strip()

    def status(self):
        return {"configured": self.directory is not None, "url": self.url}

    def start(self):
        with self.lock:
            if self.url:
                return self.status()
            if not self.directory or not (self.directory / "index.html").is_file():
                raise HTTPException(409, "Set HARNESS_PREVIEW_DIR to a built site containing index.html.")
            try:
                source = str(self.directory)
                if self.prefix:
                    source = subprocess.check_output(
                        [*self.prefix, "wslpath", "-a", self.directory.as_posix()], text=True, timeout=30,
                    ).strip()
                if "," in source:
                    raise HTTPException(409, "Docker bind paths must exclude commas.")
                self.docker(
                    "run", "--detach", "--rm", "--pull=never", "--init", "--name", self.name,
                    "--publish", "127.0.0.1::8000", "--read-only", "--user", "10001:10001",
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "128m",
                    "--cpus", "1", "--pids-limit", "64",
                    "--mount", f"type=bind,source={source},target=/work,readonly",
                    "agent-harness-sandbox:local", "python", "-m", "http.server", "8000",
                    "--directory", "/work",
                )
                port = self.docker("port", self.name, "8000/tcp")
                if not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", port):
                    raise ValueError("Expected one loopback port.")
                self.url = f"http://{port}"
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                try:
                    self.docker("rm", "--force", self.name)
                except (OSError, subprocess.SubprocessError):
                    pass
                raise HTTPException(503, "Preview startup failed. Check Docker and the local sandbox image.") from error
            return self.status()

    def stop(self):
        with self.lock:
            if self.url:
                try:
                    if self.docker("ps", "-aq", "--filter", f"name=^/{self.name}$"):
                        self.docker("rm", "--force", self.name)
                except (OSError, subprocess.SubprocessError) as error:
                    raise HTTPException(503, "Docker could not stop the preview.") from error
                self.url = None
            return self.status()


@router.get("/preview")
def preview(request: Request):
    return request.app.state.preview.status()


@router.post("/preview")
def start_preview(request: Request):
    return request.app.state.preview.start()


@router.delete("/preview")
def stop_preview(request: Request):
    return request.app.state.preview.stop()


@router.get("/snapshot")
def snapshot(request: Request):
    inference = request.app.state.inference
    with inference.db.connection() as conn:
        conn.execute("BEGIN")
        agents = conn.execute(
            """SELECT id,name,profile FROM agents LEFT JOIN agent_profiles
               ON (agent_profiles.user_id,agent_profiles.workspace_id,agent_id)
                = (agents.user_id,agents.workspace_id,agents.id)
               WHERE agents.user_id=? AND agents.workspace_id=? ORDER BY created_at DESC,id""", inference.scope,
        ).fetchall()
        tasks = conn.execute(
            """SELECT t.id,t.agent_id,t.goal,b.budget FROM tasks t JOIN task_budgets b
               ON (t.user_id,t.workspace_id,t.id)=(b.user_id,b.workspace_id,b.task_id)
               WHERE t.user_id=? AND t.workspace_id=? ORDER BY t.created_at DESC,t.id""", inference.scope,
        ).fetchall()
        jobs = conn.execute(
            """SELECT id,task_id,connection,state,reason,retry_at FROM inference_jobs
               WHERE user_id=? AND workspace_id=? ORDER BY rowid DESC""", inference.scope,
        ).fetchall()
        runs = conn.execute(
            """SELECT id,state,json_extract(action,'$.spec.goal') AS goal,
                      json_extract(result,'$.blocker') AS blocker,
                      json_array_length(result,'$.cards') AS handoffs
               FROM swarm_runs JOIN approvals USING(user_id,workspace_id,id)
               WHERE user_id=? AND workspace_id=? ORDER BY swarm_runs.rowid DESC""", inference.scope,
        ).fetchall()
        swarm_jobs = conn.execute(
            """SELECT job_id FROM swarm_steps WHERE user_id=? AND workspace_id=?""", inference.scope,
        ).fetchall()
    return {
        "agents": [{**dict(a), "profile": json.loads(a["profile"] or "null")} for a in agents],
        "tasks": [{**dict(t), "budget": json.loads(t["budget"])} for t in tasks],
        "jobs": list(map(dict, jobs)), "runs": list(map(dict, runs)),
        "swarm_jobs": [row["job_id"] for row in swarm_jobs],
    }


@router.get("/events")
async def events(request: Request, after: int = Query(0, ge=0)):
    cursor = request.headers.get("last-event-id", str(after))
    if not re.fullmatch(r"[0-9]{1,18}", cursor):
        raise HTTPException(400, "Invalid notification cursor.")

    async def stream():
        position = int(cursor)
        previous = ""
        while not await request.is_disconnected():
            batch = await run_in_threadpool(request.app.state.notifications.list_after, position)
            for event in batch:
                position = event["id"]
                yield f"id: {position}\nevent: notification\ndata: {json.dumps(event)}\n\n"
            data = json.dumps(await run_in_threadpool(snapshot, request))
            if data != previous:
                previous = data
                yield f"event: snapshot\ndata: {data}\n\n"
            else:
                yield ": heartbeat\n\n"
            if len(batch) < 100:
                await asyncio.sleep(2)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@router.post("/panic")
def panic(request: Request):
    swarms = request.app.state.swarms
    with swarms.gate:
        with swarms.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE persistent_mode SET enabled=0 WHERE user_id=? AND workspace_id=?", swarms.scope)
            conn.execute("""UPDATE approvals SET status='denied' WHERE user_id=? AND workspace_id=?
                            AND status='pending'""", swarms.scope)
            runs = conn.execute(
                """UPDATE swarm_runs SET state='cancelled',result=? WHERE user_id=? AND workspace_id=?
                   AND state IN ('pending','ready','paused','running','interrupted')""",
                (json.dumps({"blocker": "Stopped from the desktop."}), *swarms.scope),
            ).rowcount
            jobs = conn.execute(
                """UPDATE inference_jobs SET state='cancelled',reason='panic',retry_at=NULL
                   WHERE user_id=? AND workspace_id=? AND state IN ('ready','paused','running')""", swarms.scope,
            ).rowcount
        failures = 0
        for box in list(swarms.sandboxes):
            try:
                box.stop()
                swarms.sandboxes.discard(box)
            except (OSError, subprocess.SubprocessError):
                failures += 1
        try:
            request.app.state.preview.stop()
        except HTTPException:
            failures += 1
    return {"runs": runs, "jobs": jobs, "teardown_failures": failures}
