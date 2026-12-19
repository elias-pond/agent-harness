import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from .context import Context, Message
from .db import Database


class Event(BaseModel):
    id: str
    kind: Literal["append", "fork", "rewind"]
    branch: str
    parent: str | None = None
    message: Message | None = None
    checkpoint: Context | None = None


@dataclass
class SessionHistory:
    heads: dict[str, str | None] = field(default_factory=lambda: {"main": None})
    messages: dict[str, Event] = field(default_factory=dict)

    def apply(self, event: Event) -> None:
        if event.kind == "append":
            self.messages[event.id] = event
            self.heads[event.branch] = event.id
        else:
            self.heads[event.branch] = event.parent

    def head(self, branch: str) -> str | None:
        if branch not in self.heads:
            raise RecordMissing("branch")
        return self.heads[branch]

    def context(self, branch: str) -> Context:
        head = self.head(branch)
        recent: list[Message] = []
        snapshot = Context()
        while head is not None:
            event = self.messages[head]
            if event.checkpoint is not None:
                snapshot = event.checkpoint
                break
            if event.message is None:
                raise ValueError("append record has no message")
            recent.append(event.message)
            head = event.parent
        return Context(summary=snapshot.summary, messages=[*snapshot.messages, *reversed(recent)])

    def is_ancestor(self, branch: str, target: str | None) -> bool:
        head = self.head(branch)
        while head != target:
            if head is None:
                return False
            head = self.messages[head].parent
        return True


class BranchExists(ValueError):
    """The requested branch name is already in use."""


class InvalidRewind(ValueError):
    """The target is outside the branch's ancestry."""


class RecordMissing(LookupError):
    """A session, branch, or message event could not be found."""


@dataclass(frozen=True)
class SessionStore:
    db: Database
    directory: Path
    user_id: str
    workspace_id: str

    def create(self) -> str:
        with self.db.connection() as conn:
            return self.create_in(conn)

    def create_in(self, conn: sqlite3.Connection, first: Message | None = None) -> str:
        """Publish a new session and its owning run in the caller's transaction."""
        session_id = uuid4().hex
        conn.execute(
            "INSERT INTO sessions (id, user_id, workspace_id) VALUES (?, ?, ?)",
            (session_id, self.user_id, self.workspace_id),
        )
        if first:
            event = Event(id=uuid4().hex, kind="append", branch="main", message=first)
            self._record(self._path(conn, session_id), 0, event)
        return session_id

    def _path(self, conn: sqlite3.Connection, session_id: str) -> Path:
        row = conn.execute(
            "SELECT id FROM sessions WHERE id = ? AND user_id = ? AND workspace_id = ?",
            (session_id, self.user_id, self.workspace_id),
        ).fetchone()
        if row is None:
            raise RecordMissing("session")
        return self.directory / f"{session_id}.jsonl"

    def _load(self, path: Path) -> tuple[SessionHistory, int]:
        """Replay committed lines and return the offset after the last complete line."""
        history = SessionHistory()
        committed = 0
        if path.exists():
            with path.open("rb") as log:
                for line in log:
                    if not line.endswith(b"\n"):
                        break
                    history.apply(Event.model_validate_json(line))
                    committed += len(line)
        return history, committed

    def _record(self, path: Path, committed: int, event: Event) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as log:
            log.truncate(committed)
            log.write(event.model_dump_json(exclude_none=True).encode("utf-8") + b"\n")
            log.flush()
            os.fsync(log.fileno())

    def read(self, session_id: str) -> SessionHistory:
        with self.db.connection() as conn:
            return self._load(self._path(conn, session_id))[0]

    def append(self, session_id: str, branch: str, message: Message) -> str:
        with self.db.connection() as conn:
            # SQLite serializes replay and append across threads and server processes.
            conn.execute("BEGIN IMMEDIATE")
            path = self._path(conn, session_id)
            history, committed = self._load(path)
            before = history.context(branch)
            after = before.advanced(message)
            event = Event(
                id=uuid4().hex,
                kind="append",
                branch=branch,
                parent=history.heads[branch],
                message=message,
                checkpoint=after if len(after.messages) <= len(before.messages) else None,
            )
            self._record(path, committed, event)
            return event.id

    def fork(self, session_id: str, source: str, branch: str, at: str | None = None) -> str | None:
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            path = self._path(conn, session_id)
            history, committed = self._load(path)
            source_head = history.head(source)
            if branch in history.heads:
                raise BranchExists(branch)
            if at is not None and at not in history.messages:
                raise RecordMissing("event")
            target = source_head if at is None else at
            self._record(path, committed, Event(
                id=uuid4().hex, kind="fork", branch=branch, parent=target,
            ))
            return target

    def rewind(self, session_id: str, branch: str, to: str | None) -> None:
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            path = self._path(conn, session_id)
            history, committed = self._load(path)
            if not history.is_ancestor(branch, to):
                raise InvalidRewind("rewind target must be a branch ancestor")
            self._record(path, committed, Event(
                id=uuid4().hex, kind="rewind", branch=branch, parent=to,
            ))
