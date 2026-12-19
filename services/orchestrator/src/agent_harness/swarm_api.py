"""Run-scoped approvals and durable inference checkpoints for the local swarm."""

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from filelock import FileLock, Timeout
from langchain_core.tools import ToolException
from pydantic import BaseModel, StrictBool, ValidationError

from .context import Message
from .discovery import Discovery
from .inference import Inference, JobConflict, JobMissing
from .models import Budget, Generation
from .sandbox import DockerSandbox, ExecutionError, git
from .sessions import SessionStore
from .swarm import WARNING, Coordinator, Role, Spec
from .tools import workspace_path


class Paused(Exception):
    pass


class Swarms:
    def __init__(self, root: Path, inference: Inference, sessions: SessionStore, distro: str | None,
                 discovery: Discovery):
        self.root = root.resolve()
        self.inference, self.sessions, self.distro = inference, sessions, distro
        self.db, self.scope = inference.db, inference.scope
        self.discovery = discovery
        self.gate = RLock()
        self.sandboxes: set[DockerSandbox] = set()

    @contextmanager
    def active(self, run_id: str):
        with self.gate:
            with self.db.connection() as conn:
                row = conn.execute("SELECT state FROM swarm_runs WHERE user_id=? AND workspace_id=? AND id=?",
                                   (*self.scope, run_id)).fetchone()
            if row["state"] != "running":
                raise ExecutionError("Run stopped.")
            yield

    @contextmanager
    def sandbox(self, run_id: str, sandbox):
        if not isinstance(sandbox, DockerSandbox):
            yield None
            return
        with self.active(run_id):
            sandbox.__enter__()
            self.sandboxes.add(sandbox)
        try:
            yield sandbox
        finally:
            with self.gate:
                sandbox.stop()
                self.sandboxes.discard(sandbox)

    def prepare(self, spec: Spec):
        for packet in spec.packets:
            for path in packet.paths:
                try:
                    workspace_path(self.root, path)
                except ToolException as error:
                    raise JobConflict("Reserved or linked path.") from error
        roles = [spec.headmaster, spec.worker, spec.mid, spec.reviewer or spec.headmaster]
        if any(role.connection not in self.inference.models for role in roles):
            raise JobConflict("Unknown swarm model connection.")
        try:
            skills = {name: self.discovery.load(name) for name in {role.skill for role in roles if role.skill}}
        except (HTTPException, OSError) as error:
            raise JobConflict("A selected skill could not be loaded.") from error
        return {
            "project": str(self.root), "spec": spec.model_dump(),
            "skills": skills,
            "models": {r.connection: self.inference.models[r.connection].model_dump(mode="json") for r in roles},
            "warning": WARNING,
        }

    def insert_run(self, conn, spec: Spec, action: dict) -> str:
        run_id = uuid4().hex
        session = self.sessions.create_in(conn, Message(role="user", content=spec.goal))
        conn.execute(
            "INSERT INTO approvals (user_id,workspace_id,id,action,status) VALUES (?,?,?,?,?)",
            (*self.scope, run_id, json.dumps(action), "autonomous" if spec.full_autonomy else "pending"),
        )
        conn.execute(
            "INSERT INTO swarm_runs (user_id,workspace_id,id,session_id,state) VALUES (?,?,?,?,?)",
            (*self.scope, run_id, session, "ready" if spec.full_autonomy else "pending"),
        )
        return run_id

    def submit(self, spec: Spec):
        action = self.prepare(spec)
        with self.db.connection() as conn:
            run_id = self.insert_run(conn, spec, action)
        return self.get(run_id)

    def get(self, run_id: str):
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT r.*, a.action, a.status AS approval FROM swarm_runs r
                   JOIN approvals a USING(user_id,workspace_id,id)
                   WHERE user_id=? AND workspace_id=? AND id=?""", (*self.scope, run_id),
            ).fetchone()
            if not row:
                raise JobMissing("swarm")
            jobs = conn.execute(
                """SELECT s.step,s.job_id,j.state,j.reason FROM swarm_steps s
                   JOIN inference_jobs j USING(user_id,workspace_id)
                   WHERE s.job_id=j.id AND s.user_id=? AND s.workspace_id=? AND s.run_id=?""",
                (*self.scope, run_id),
            ).fetchall()
        return {**dict(row), "action": json.loads(row["action"]), "result": json.loads(row["result"] or "{}"),
                "jobs": [dict(job) for job in jobs]}

    def decide(self, run_id: str, allow: bool):
        with self.db.connection() as conn:
            updated = conn.execute(
                """UPDATE approvals SET status=? WHERE user_id=? AND workspace_id=? AND id=? AND status='pending'
                   AND EXISTS (SELECT 1 FROM swarm_runs WHERE user_id=? AND workspace_id=? AND id=?)""",
                ("approved" if allow else "denied", *self.scope, run_id, *self.scope, run_id),
            )
            if not updated.rowcount:
                raise JobConflict("A pending swarm approval is required.")
            conn.execute("UPDATE swarm_runs SET state=? WHERE user_id=? AND workspace_id=? AND id=?",
                         ("ready" if allow else "denied", *self.scope, run_id))
        return self.get(run_id)

    def ask(self, run: dict, step: str, role: Role, payload: dict, tokens: int = 65536) -> str:
        """Replay finished steps and reuse the same capped task across worker escalations."""
        with self.active(run["id"]):
            job_id = self.step_job(run, step, role, payload, tokens)
        job = self.inference.get(job_id)
        if job.state == "ready":
            try:
                job = self.inference.run(job_id)
            except JobConflict:
                job = self.inference.get(job_id)
        with self.active(run["id"]):
            if job.state != "completed":
                raise Paused()
            return job.completion.text

    def step_job(self, run: dict, step: str, role: Role, payload: dict, tokens: int) -> str:
        scope = (*self.scope, run["id"])
        group = step.split("/")[0]
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT s.step,j.id,j.task_id FROM swarm_steps s JOIN inference_jobs j USING(user_id,workspace_id)
                   WHERE s.job_id=j.id AND s.user_id=? AND s.workspace_id=? AND s.run_id=?""", scope,
            ).fetchall()
        job_id = next((row["id"] for row in rows if row["step"] == step), None)
        if job_id is None:
            if role.skill:
                payload = {**payload, "skill": run["action"]["skills"][role.skill]}
            body = json.dumps({"instructions": role.instructions, **payload}, ensure_ascii=False)
            if len(body) > 32768:
                raise ExecutionError("Worker context exceeds eight messages. Split the packet.")
            messages = [Message(role="user", content=body[i:i+4096]) for i in range(0, len(body), 4096)]
            request = Generation(messages=messages, thinking=role.thinking, max_output_tokens=4096,
                                 approve_external=True)
            task_id = next((row["task_id"] for row in rows if row["step"].split("/")[0] == group), None)
            if not task_id:
                budget = Budget(tokens=tokens, usd_micros=run["action"]["spec"]["usd_micros"])
                agent = self.inference.create_agent(group, budget)
                task_id = self.inference.create_task(agent, payload.get("packet", payload)["goal"], budget)
            job_id = self.inference.create_job(task_id, role.connection, request)
            with self.db.connection() as conn:
                conn.execute("INSERT INTO swarm_steps VALUES (?,?,?,?,?)", (*scope, step, job_id))
        return job_id

    def execution_lock(self, run_id: str):
        return FileLock(self.db.path.parent / f"run-{run_id}.lock", timeout=0)

    def execute(self, run_id: str, *, scheduled: bool = False):
        run = self.get(run_id)
        try:
            with self.execution_lock(run["id"]):
                return self._execute(self.get(run_id), scheduled)
        except Timeout as error:
            raise JobConflict("Run is already executing.") from error

    def _execute(self, run: dict, scheduled: bool):
        run_id = run["id"]
        action = run["action"]
        changed = action["project"] != str(self.root) or any(
            name not in self.inference.models or self.inference.models[name].model_dump(mode="json") != model
            for name, model in action["models"].items()
        )
        if changed and not scheduled:
            raise JobConflict("Project or model settings changed. Submit a fresh run.")
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if scheduled and not conn.execute(
                """SELECT 1 FROM schedules s JOIN persistent_mode p USING(user_id,workspace_id)
                   WHERE user_id=? AND workspace_id=? AND s.id=? AND s.enabled=1 AND p.enabled=1""",
                (*self.scope, action.get("schedule_id")),
            ).fetchone():
                raise JobConflict("Scheduled dispatch disabled.")
            claimed = conn.execute(
                """UPDATE swarm_runs SET state='running' WHERE user_id=? AND workspace_id=? AND id=?
                   AND state IN ('ready','paused')""", (*self.scope, run_id),
            )
            if not claimed.rowcount:
                raise JobConflict("Run must be approved and ready or paused.")
        state, result = "failed", {"blocker": "Execution interrupted."}
        try:
            if changed:
                raise ExecutionError("Project or model settings changed. Submit a fresh run.")
            if Path(git(self.root, "rev-parse", "--show-toplevel")).resolve() != self.root:
                raise ExecutionError("Select the Git repository root.")
            base = run["base"] or git(self.root, "rev-parse", "HEAD")
            with self.db.connection() as conn:
                conn.execute("UPDATE swarm_runs SET base=? WHERE user_id=? AND workspace_id=? AND id=?",
                             (base, *self.scope, run_id))
            spec = Spec.model_validate(action["spec"])
            context = self.sessions.read(run["session_id"]).context("main")
            if not context.messages or context.messages[0].content != spec.goal:
                raise ExecutionError("Run session changed. Submit a fresh run.")

            def ask(step, role, payload, tokens=65536):
                return self.ask(run, step, role, payload, tokens)

            outcome = Coordinator(self.root, base, run_id, spec, ask, self.distro,
                                  guard=lambda: self.active(run_id),
                                  sandbox_context=lambda box: self.sandbox(run_id, box)).execute()
            result = {"cards": [card.model_dump() for card in outcome["cards"]],
                      "branch": outcome.get("branch"), "blocker": outcome.get("blocker")}
            state = "completed" if result["branch"] else "blocked"
            for card in result["cards"]:
                self.sessions.append(run["session_id"], "main", Message(role="assistant", content=json.dumps(card)))
        except Paused:
            state, result = "paused", {"blocker": "Resolve outstanding inference jobs before resuming."}
        except ExecutionError as error:
            result = {"blocker": str(error)}
        except (OSError, subprocess.SubprocessError, ToolException, ValidationError, UnicodeError):
            result = {"blocker": "Invalid model output, unsafe file, or unavailable execution environment."}
        finally:
            with self.db.connection() as conn:
                conn.execute("""UPDATE swarm_runs SET state=?,result=?
                                WHERE user_id=? AND workspace_id=? AND id=? AND state='running'""",
                             (state, json.dumps(result), *self.scope, run_id))
        return self.get(run_id)


router = APIRouter(prefix="/swarms")


def service(request: Request) -> Swarms:
    return request.app.state.swarms


Service = Annotated[Swarms, Depends(service)]


class Decision(BaseModel):
    approve: StrictBool


@router.post("", status_code=201)
def submit(spec: Spec, swarms: Service):
    return swarms.submit(spec)


@router.get("/{run_id}")
def inspect_run(run_id: str, swarms: Service):
    return swarms.get(run_id)


@router.post("/{run_id}/decision")
def decide(run_id: str, decision: Decision, swarms: Service):
    return swarms.decide(run_id, decision.approve)


@router.post("/{run_id}/run")
def execute(run_id: str, swarms: Service):
    return swarms.execute(run_id)
