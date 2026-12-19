import asyncio
import ipaddress
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, Query, Request, Response
from fastapi import Path as PathParameter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .background_api import poll, router as background_router
from .config import Settings
from .discovery import Discovery
from .desktop_api import Preview, router as desktop_router
from .notifications import Notifications, adapters
from .scheduler import Scheduler
from .context import Context, Message
from .db import LOCAL_USER_ID, LOCAL_WORKSPACE_ID, Database
from .inference import Inference, JobConflict, JobMissing
from .inference_api import router as inference_router
from .memory import Memory
from .models import load_models
from .oauth import CALLBACK, ChatGPTLogin, CredentialVault
from .providers import ProviderClient, ProviderFailure
from .sessions import BranchExists, InvalidRewind, RecordMissing, SessionStore
from .swarm_api import Swarms, router as swarm_router

Branch = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]
EventId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
SessionId = Annotated[str, PathParameter(pattern=r"^[0-9a-f]{32}$")]


class ForkRequest(BaseModel):
    source: Branch = "main"
    branch: Branch
    at: EventId | None = None


class RewindRequest(BaseModel):
    to: EventId | None


class MemoryEntry(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=4_096)


def create_app(settings: Settings | None = None, *, transport: httpx.BaseTransport | None = None) -> FastAPI:
    config = settings or Settings.from_root(Path.cwd())
    host = config.options.get("HARNESS_BIND_HOST") or "127.0.0.1"
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError as error:
        raise ValueError("HARNESS_BIND_HOST must be an IP address.") from error
    token = config.options.get("HARNESS_API_TOKEN") or ""
    if not loopback and (len(token) < 32 or not token.isascii() or not token.isprintable() or " " in token):
        raise ValueError("Non-loopback binding requires HARNESS_API_TOKEN with at least 32 printable ASCII characters.")
    db = Database(config.data_dir / "state.sqlite3")
    sessions = SessionStore(db, config.data_dir / "sessions", LOCAL_USER_ID, LOCAL_WORKSPACE_ID)
    memory = Memory(db, config.workspace_root, LOCAL_USER_ID, LOCAL_WORKSPACE_ID)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not config.workspace_root.is_dir():
            raise ValueError("HARNESS_WORKSPACE_ROOT must be an existing directory")
        # Startup awaits the blocking SQLite work without occupying the event loop.
        await run_in_threadpool(db.initialize)
        models = load_models(config.options)
        scope = (LOCAL_USER_ID, LOCAL_WORKSPACE_ID)
        with httpx.Client(timeout=30.0, transport=transport, trust_env=False) as http:
            vault = CredentialVault(scope, lambda: config.options.get("HARNESS_CREDENTIAL_KEY"))
            providers = ProviderClient(http, config.options, stored_key=lambda provider: vault.api_key(db, provider))
            login = ChatGPTLogin(db, vault, http, config.options)
            app.state.inference = Inference(db, scope, models, providers, login)
            app.state.discovery = Discovery(config.options)
            app.state.swarms = Swarms(config.workspace_root, app.state.inference, sessions,
                                       config.options.get("HARNESS_DOCKER_WSL"), app.state.discovery)
            scheduler = Scheduler(app.state.swarms)
            app.state.scheduler = scheduler
            app.state.webhook_token = config.options.get("HARNESS_WEBHOOK_TOKEN")
            app.state.notifications = Notifications(db, scope, adapters(http, config.options))
            app.state.preview = Preview(config.options.get("HARNESS_PREVIEW_DIR"),
                                        config.options.get("HARNESS_DOCKER_WSL"))
            await run_in_threadpool(scheduler.reconcile)
            stop = asyncio.Event()
            operations = (app.state.inference.run_due, scheduler.tick, scheduler.dispatch,
                          app.state.notifications.deliver)
            tasks = [asyncio.create_task(poll(operation, stop)) for operation in operations]
            try:
                yield
            finally:
                stop.set()
                await asyncio.gather(*tasks)
                await run_in_threadpool(app.state.preview.stop)

    app = FastAPI(title="Agent Harness", version="0.1.0", lifespan=lifespan)
    allowed_hosts = ["localhost", "127.0.0.1", host]
    allowed_hosts.extend(item.strip() for item in (config.options.get("HARNESS_ALLOWED_HOSTS") or "").split(",")
                         if item.strip())
    if any("*" in item for item in allowed_hosts):
        raise ValueError("Wildcard hosts are disabled.")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    app.include_router(inference_router)
    app.include_router(swarm_router)
    app.include_router(background_router)
    app.include_router(desktop_router)
    if directory := config.options.get("HARNESS_DESKTOP_DIST"):
        app.mount("/desktop", StaticFiles(directory=directory, html=True), name="desktop")

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        if not loopback:
            authorization = request.headers.get("authorization", "")
            if not secrets.compare_digest(authorization.encode("utf-8"), f"Bearer {token}".encode("ascii")):
                return JSONResponse({"detail": "Bearer authentication required."}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"})
        if request.method == "GET" and request.url.path == CALLBACK:
            return await call_next(request)
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}"
        ):
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/desktop/"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "frame-src http://127.0.0.1:*; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
            )
        return response

    @app.exception_handler(RecordMissing)
    async def missing_record(_request: Request, _error: RecordMissing) -> JSONResponse:
        return JSONResponse({"detail": "Session, branch, or event not found."}, status_code=404)

    @app.exception_handler(JobMissing)
    async def missing_job_record(_request: Request, _error: JobMissing) -> JSONResponse:
        return JSONResponse({"detail": "Record not found."}, status_code=404)

    @app.exception_handler(JobConflict)
    async def conflicting_job(_request: Request, error: JobConflict) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(ProviderFailure)
    async def provider_error(_request: Request, error: ProviderFailure) -> JSONResponse:
        return JSONResponse({"detail": error.reason}, status_code=409,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.exception_handler(BranchExists)
    @app.exception_handler(InvalidRewind)
    async def session_conflict(_request: Request, error: ValueError) -> JSONResponse:
        detail = "Branch already exists." if isinstance(error, BranchExists) else str(error)
        return JSONResponse({"detail": detail}, status_code=409)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/sessions", status_code=201)
    def create_session() -> dict[str, str]:
        return {"session_id": sessions.create()}

    @app.get("/sessions/{session_id}/branches")
    def branches(session_id: SessionId) -> dict[str, str | None]:
        return sessions.read(session_id).heads

    @app.post("/sessions/{session_id}/branches", status_code=201)
    def fork(session_id: SessionId, request: ForkRequest) -> dict[str, str | None]:
        return {"head": sessions.fork(session_id, request.source, request.branch, request.at)}

    @app.get("/sessions/{session_id}/branches/{branch}/context")
    def context(session_id: SessionId, branch: Branch) -> Context:
        return sessions.read(session_id).context(branch)

    @app.post("/sessions/{session_id}/branches/{branch}/messages", status_code=201)
    def append(session_id: SessionId, branch: Branch, message: Message) -> dict[str, str]:
        return {"event_id": sessions.append(session_id, branch, message)}

    @app.post("/sessions/{session_id}/branches/{branch}/rewind", status_code=204)
    def rewind(session_id: SessionId, branch: Branch, request: RewindRequest) -> Response:
        sessions.rewind(session_id, branch, request.to)
        return Response(status_code=204)

    @app.post("/memory", status_code=201)
    def remember(entry: MemoryEntry) -> dict[str, int]:
        return {"id": memory.remember(entry.title, entry.body)}

    @app.get("/memory")
    def recall(q: Annotated[str, Query(min_length=1, max_length=200)]) -> list[dict]:
        return memory.search(q)

    @app.get("/memory/notes")
    def notes() -> dict[str, str]:
        return memory.repository_notes()

    return app
