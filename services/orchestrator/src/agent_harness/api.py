from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request, Response
from fastapi import Path as PathParameter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import Settings
from .context import Context, Message
from .db import LOCAL_USER_ID, LOCAL_WORKSPACE_ID, Database
from .memory import Memory
from .sessions import BranchExists, InvalidRewind, RecordMissing, SessionStore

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


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings.from_root(Path.cwd())
    db = Database(config.data_dir / "state.sqlite3")
    sessions = SessionStore(db, config.data_dir / "sessions", LOCAL_USER_ID, LOCAL_WORKSPACE_ID)
    memory = Memory(db, config.workspace_root, LOCAL_USER_ID, LOCAL_WORKSPACE_ID)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if not config.workspace_root.is_dir():
            raise ValueError("HARNESS_WORKSPACE_ROOT must be an existing directory")
        # Startup awaits the blocking SQLite work without occupying the event loop.
        await run_in_threadpool(db.initialize)
        yield

    app = FastAPI(title="Agent Harness", version="0.1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}"
        ):
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, status_code=403)
        return await call_next(request)

    @app.exception_handler(RecordMissing)
    async def missing_record(_request: Request, _error: RecordMissing) -> JSONResponse:
        return JSONResponse({"detail": "Session, branch, or event not found."}, status_code=404)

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
