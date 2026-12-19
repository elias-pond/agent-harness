CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS workspaces (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, id)
);

CREATE TABLE IF NOT EXISTS agents (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tasks (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    agent_id TEXT,
    goal TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, workspace_id, agent_id) REFERENCES agents(user_id, workspace_id, id)
);

CREATE TABLE IF NOT EXISTS sessions (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS sessions_log_id ON sessions(id);

CREATE TABLE IF NOT EXISTS usage_events (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    task_id TEXT,
    agent_id TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
    cost_usd_micros INTEGER CHECK (cost_usd_micros >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, workspace_id, task_id) REFERENCES tasks(user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, agent_id) REFERENCES agents(user_id, workspace_id, id)
);

CREATE INDEX IF NOT EXISTS usage_events_window
    ON usage_events(user_id, workspace_id, created_at);

CREATE TABLE IF NOT EXISTS credentials (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    provider TEXT NOT NULL,
    ciphertext BLOB NOT NULL CHECK (typeof(ciphertext) = 'blob'),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS approvals (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    task_id TEXT,
    action TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, workspace_id, task_id) REFERENCES tasks(user_id, workspace_id, id)
);

CREATE TABLE IF NOT EXISTS schedules (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    agent_id TEXT,
    trigger_kind TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, workspace_id, agent_id) REFERENCES agents(user_id, workspace_id, id)
);

CREATE TABLE IF NOT EXISTS memory_entries (
    id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS memory_entries_scope ON memory_entries(user_id, workspace_id);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
    USING fts5(title, body, content='memory_entries', content_rowid='id');

CREATE TRIGGER IF NOT EXISTS memory_entries_insert AFTER INSERT ON memory_entries BEGIN
    INSERT INTO memory_fts (rowid, title, body) VALUES (new.id, new.title, new.body);
END;

CREATE TRIGGER IF NOT EXISTS memory_entries_delete AFTER DELETE ON memory_entries BEGIN
    INSERT INTO memory_fts (memory_fts, rowid, title, body)
        VALUES ('delete', old.id, old.title, old.body);
END;

CREATE TRIGGER IF NOT EXISTS memory_entries_update AFTER UPDATE ON memory_entries BEGIN
    INSERT INTO memory_fts (memory_fts, rowid, title, body)
        VALUES ('delete', old.id, old.title, old.body);
    INSERT INTO memory_fts (rowid, title, body) VALUES (new.id, new.title, new.body);
END;
