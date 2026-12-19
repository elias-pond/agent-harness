import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_harness.context import CONTEXT_BYTES, RECENT_MESSAGES, Context, Message
from agent_harness.db import LOCAL_USER_ID, LOCAL_WORKSPACE_ID, Database
from agent_harness.memory import Memory
from agent_harness.sessions import InvalidRewind, RecordMissing, SessionStore


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "state.sqlite3")
    db.initialize()
    return SessionStore(db, tmp_path / "history", LOCAL_USER_ID, LOCAL_WORKSPACE_ID)


def test_rewind_fork_and_compaction_keep_original_events(store):
    session = store.create()
    ids = [
        store.append(session, "main", Message(role="user", content=f"message {index}"))
        for index in range(12)
    ]
    compacted = store.read(session).context("main")
    assert len(compacted.messages) == RECENT_MESSAGES
    assert "message 0" in compacted.summary
    store.fork(session, "main", "alternate", at=ids[1])
    alternate = store.append(session, "alternate", Message(role="assistant", content="Other path"))
    with pytest.raises(InvalidRewind):
        store.rewind(session, "main", alternate)
    store.rewind(session, "main", ids[0])
    assert store.read(session).context("main").messages[0].content == "message 0"
    assert store.read(session).context("alternate").messages[-1].content == "Other path"
    store.fork(session, "main", "recovered", at=ids[-1])
    assert store.read(session).context("recovered") == compacted


def test_context_compacts_on_multibyte_input():
    context = Context()
    for index in range(3):
        context = context.advanced(Message(role="user", content=str(index) + "🌍" * 4_000))
    assert len(context.messages) == 1
    assert "user: 0" in context.summary
    assert sum(len(item.content.encode("utf-8")) for item in context.messages) <= CONTEXT_BYTES


def test_torn_line_recovery_and_concurrent_appends(store):
    session = store.create()
    first = store.append(session, "main", Message(role="user", content="initial"))
    with (store.directory / f"{session}.jsonl").open("ab") as log:
        log.write(b'{"partial":')
    assert store.read(session).head("main") == first

    def append(index):
        return store.append(session, "main", Message(role="user", content=str(index)))

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(append, range(12)))
    history = store.read(session)
    assert set(history.messages) == ids | {first}
    assert all(history.is_ancestor("main", event) for event in ids)


def test_sqlite_ownership_and_fts(store, tmp_path):
    store.db.initialize()
    with store.db.connection() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        connection.execute("INSERT INTO users (id) VALUES ('other')")
        connection.execute("INSERT INTO workspaces (user_id, id) VALUES ('other', 'default')")
        connection.execute(
            "INSERT INTO agents (user_id, workspace_id, id, name) VALUES ('local', 'default', 'a', 'Agent')",
        )
    with pytest.raises(sqlite3.IntegrityError), store.db.connection() as connection:
        connection.execute(
            """INSERT INTO tasks (user_id, workspace_id, id, agent_id, goal)
               VALUES ('other', 'default', 'task', 'a', 'Cross-user task')""",
        )
    session = store.create()
    with pytest.raises(RecordMissing):
        SessionStore(store.db, store.directory, "other", "default").read(session)
    local = Memory(store.db, tmp_path, "local", "default")
    other = Memory(store.db, tmp_path, "other", "default")
    memory_id = local.remember("Windows", "SQLite notes")
    other.remember("Private", "SQLite notes")
    assert [item["title"] for item in local.search("sqlite notes")] == ["Windows"]
    assert local.search('") OR *') == []
    (tmp_path / "MEMORY.md").write_text("Portable setup", encoding="utf-8")
    assert local.recall_tool().invoke({"query": "sqlite", "include_notes": True}) == {
        "matches": [{"id": memory_id, "title": "Windows", "excerpt": "SQLite notes"}],
        "notes": {"MEMORY.md": "Portable setup"},
    }
    with store.db.connection() as connection:
        connection.execute("UPDATE memory_entries SET body = 'PowerShell' WHERE id = ?", (memory_id,))
    assert local.search("sqlite") == []
    assert local.search("powershell")[0]["id"] == memory_id
    with store.db.connection() as connection:
        connection.execute("DELETE FROM memory_entries WHERE id = ?", (memory_id,))
    assert local.search("powershell") == []
