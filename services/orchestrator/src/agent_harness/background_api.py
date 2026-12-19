import asyncio
import logging
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, StrictBool

from .inference import JobConflict
from .scheduler import Rule, Scheduler

router = APIRouter()


async def poll(operation, stop: asyncio.Event, seconds: int = 2):
    """Run blocking work off the event loop and wait for active calls on graceful shutdown."""
    while not stop.is_set():
        try:
            await run_in_threadpool(operation)
        except JobConflict:
            # A competing runner can win a claim between selection and dispatch.
            pass
        except Exception:
            logging.getLogger(__name__).error("Background operation %s failed", operation.__name__)
        try:
            await asyncio.wait_for(stop.wait(), seconds)
        except TimeoutError:
            continue


class Toggle(BaseModel):
    enabled: StrictBool


def scheduler(request: Request) -> Scheduler:
    return request.app.state.scheduler


Service = Annotated[Scheduler, Depends(scheduler)]


@router.get("/persistent")
def status(service: Service):
    return service.mode()


@router.put("/persistent")
def set_mode(body: Toggle, service: Service):
    return service.mode(body.enabled)


@router.get("/schedules")
def schedules(service: Service):
    return service.schedules()


@router.post("/schedules", status_code=201)
def schedule(rule: Rule, service: Service):
    return {"id": service.add(rule)}


@router.put("/schedules/{schedule_id}")
def set_schedule(schedule_id: str, body: Toggle, service: Service):
    service.enable(schedule_id, body.enabled)
    return body


@router.post("/hooks/{schedule_id}")
def trigger(schedule_id: str, request: Request, service: Service,
            event_id: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.:-]{1,128}$")],
            authorization: Annotated[str | None, Header()] = None):
    token = request.app.state.webhook_token
    if not token or not secrets.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Webhook authentication required.")
    return {"run_id": service.fire(schedule_id, int(time.time()), event_id)}


@router.get("/notifications")
def notifications(request: Request, after: Annotated[int, Query(ge=0)] = 0):
    return request.app.state.notifications.list_after(after)


@router.post("/notifications/{event_id}/read")
def mark_read(event_id: int, request: Request):
    request.app.state.notifications.mark_read(event_id)
    return {"read": True}


@router.get("/skills")
def skills(request: Request):
    return request.app.state.discovery.skills()


class CreateSkill(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    instructions: str = Field(min_length=1, max_length=8192)


@router.post("/skills", status_code=201)
def create_skill(body: CreateSkill, request: Request):
    request.app.state.discovery.create(body.name, body.instructions)
    return {"name": body.name}


@router.get("/skills/{name}")
def load_skill(name: str, request: Request):
    return {"name": name, "instructions": request.app.state.discovery.load(name)}


class Search(BaseModel, extra="forbid"):
    server: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=128)
    approve_launch: StrictBool = False


@router.post("/tool_search")
async def tool_search(body: Search, request: Request):
    if not body.approve_launch:
        raise HTTPException(403, "Approve launching the configured MCP server.")
    return await request.app.state.discovery.tool_search(body.server, body.query)
