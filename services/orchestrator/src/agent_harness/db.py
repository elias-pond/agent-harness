"""SQLite connections and local workspace bootstrap."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from importlib.resources import files
from pathlib import Path

LOCAL_USER_ID = "local"
LOCAL_WORKSPACE_ID = "default"


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Give each caller a connection with automatic commit, rollback, and close."""
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn

    def initialize(self) -> None:
        """Create the schema and bootstrap the single-user scope in one transaction."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        schema = files(__package__).joinpath("schema.sql").read_text(encoding="utf-8")
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            # executescript commits any existing transaction before executing its SQL.
            conn.executescript("BEGIN IMMEDIATE;\n" + schema)
            conn.execute(
                "INSERT INTO users (id) VALUES (?) ON CONFLICT DO NOTHING",
                (LOCAL_USER_ID,),
            )
            conn.execute(
                "INSERT INTO workspaces (user_id, id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (LOCAL_USER_ID, LOCAL_WORKSPACE_ID),
            )
