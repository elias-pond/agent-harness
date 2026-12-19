import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from .inference import Inference, JobConflict, JobView
from .models import Budget, Generation, ModelId, Thinking
from .oauth import CALLBACK

router = APIRouter()


def inference(request: Request) -> Inference:
    return request.app.state.inference


Service = Annotated[Inference, Depends(inference)]
PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class AgentProfile(BaseModel):
    connection: ModelId
    thinking: Thinking
    instructions: str = Field(min_length=1, max_length=4096)


class CreateAgent(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    budget: Budget = Field(default_factory=lambda: Budget(tokens=131_072, usd_micros=1_000_000))
    profile: AgentProfile | None = None


class CreateTask(BaseModel):
    agent_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    goal: str = Field(min_length=1, max_length=4096)
    budget: Budget = Field(default_factory=Budget)


class CreateJob(BaseModel):
    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    connection: ModelId
    request: Generation


class ExecuteJob(BaseModel):
    connection: ModelId | None = None
    approve_external: bool = False


@router.get("/providers")
def connections(service: Service) -> list[dict]:
    return service.connections()


@router.put("/providers/{provider}/credential", status_code=204)
async def store_key(provider: Literal["openai", "anthropic", "gemini", "openrouter"], request: Request, service: Service):
    # Parse this secret field directly so request-validation errors never echo its value.
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > 4096:
            return JSONResponse({"detail": "Invalid API key."}, status_code=422)
        payload.extend(chunk)
    try:
        body = json.loads(payload)
    except ValueError:
        body = None
    key = body.get("key") if isinstance(body, dict) else None
    if not isinstance(key, str) or not key or any(not 33 <= ord(char) <= 126 for char in key):
        return JSONResponse({"detail": "Invalid API key."}, status_code=422)

    def persist() -> None:
        with service.db.connection() as conn:
            service.login.vault.put(conn, provider, f"api-key:{provider}", {"key": key})

    await run_in_threadpool(persist)
    return Response(status_code=204, headers=PRIVATE_HEADERS)


@router.post("/auth/chatgpt/start")
def start_login(service: Service) -> JSONResponse:
    return JSONResponse({"authorization_url": service.login.start()}, headers=PRIVATE_HEADERS)


@router.get(CALLBACK, include_in_schema=False)
def finish_login(request: Request, service: Service) -> RedirectResponse:
    params = request.query_params
    service.login.finish(params.get("state", ""), params.get("code"), params.get("client_id"), params.get("error"))
    return RedirectResponse("/auth/chatgpt/connected", status_code=303, headers=PRIVATE_HEADERS)


@router.get("/auth/chatgpt/connected", include_in_schema=False)
def connected(service: Service) -> PlainTextResponse:
    status = "ChatGPT is connected. You can close this window." if service.login.connected() else "ChatGPT is disconnected."
    return PlainTextResponse(status, headers=PRIVATE_HEADERS)


@router.post("/inference/agents", status_code=201)
def create_agent(body: CreateAgent, service: Service) -> dict[str, str]:
    if body.profile:
        service._model(body.profile.connection)
    return {"agent_id": service.create_agent(body.name, body.budget,
                                             body.profile.model_dump_json() if body.profile else None)}


@router.put("/inference/agents/{agent_id}/profile", status_code=204)
def update_profile(agent_id: str, body: AgentProfile, service: Service) -> Response:
    service._model(body.connection)
    with service.db.connection() as conn:
        service._lookup(conn, "agents", agent_id)
        conn.execute("""INSERT INTO agent_profiles VALUES (?, ?, ?, ?)
                        ON CONFLICT(user_id, workspace_id, agent_id) DO UPDATE SET profile=excluded.profile""",
                     (*service.scope, agent_id, body.model_dump_json()))
    return Response(status_code=204)


@router.post("/inference/tasks", status_code=201)
def create_task(body: CreateTask, service: Service) -> dict[str, str]:
    return {"task_id": service.create_task(body.agent_id, body.goal, body.budget)}


@router.post("/inference/jobs", status_code=201)
def create_job(body: CreateJob, service: Service) -> JobView:
    return service.get(service.create_job(body.task_id, body.connection, body.request))


@router.put("/inference/tasks/{task_id}/budget", status_code=204)
def update_task_budget(task_id: str, body: Budget, service: Service) -> Response:
    with service.db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        service._lookup(conn, "tasks", task_id)
        if conn.execute(
            """SELECT 1 FROM swarm_steps s JOIN inference_jobs j
               ON (s.user_id,s.workspace_id,s.job_id)=(j.user_id,j.workspace_id,j.id)
               WHERE j.user_id=? AND j.workspace_id=? AND j.task_id=?""", (*service.scope, task_id),
        ).fetchone():
            raise JobConflict("Swarm budgets are fixed by the run approval.")
        conn.execute("""INSERT INTO task_budgets VALUES (?, ?, ?, ?)
                        ON CONFLICT(user_id, workspace_id, task_id) DO UPDATE SET budget=excluded.budget""",
                     (*service.scope, task_id, body.model_dump_json()))
    return Response(status_code=204)


@router.get("/inference/jobs/{job_id}")
def get_job(job_id: str, service: Service) -> JobView:
    return service.get(job_id)


@router.post("/inference/jobs/{job_id}/run")
def run_job(job_id: str, body: ExecuteJob, service: Service) -> JobView:
    return service.run(job_id, body.connection, body.approve_external)


@router.get("/usage/{connection:path}")
def usage(connection: str, service: Service) -> dict:
    return service.usage(connection)


@router.post("/usage/{connection:path}")
def refresh_usage(connection: str, service: Service) -> dict:
    return service.usage(connection, refresh=True)
