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

CREATE INDEX IF NOT EXISTS usage_events_by_agent
    ON usage_events(user_id, workspace_id, agent_id);
CREATE INDEX IF NOT EXISTS usage_events_by_task
    ON usage_events(user_id, workspace_id, task_id);

CREATE TABLE IF NOT EXISTS agent_budgets (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    budget TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id, agent_id),
    FOREIGN KEY (user_id, workspace_id, agent_id)
        REFERENCES agents(user_id, workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS task_budgets (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    budget TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id, task_id),
    FOREIGN KEY (user_id, workspace_id, task_id)
        REFERENCES tasks(user_id, workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS agent_profiles (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    profile TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id, agent_id),
    FOREIGN KEY (user_id, workspace_id, agent_id)
        REFERENCES agents(user_id, workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS inference_jobs (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    connection TEXT NOT NULL,
    request TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'ready',
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at INTEGER,
    reason TEXT,
    result TEXT,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_cost INTEGER,
    started_at INTEGER,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, task_id) REFERENCES tasks(user_id, workspace_id, id)
);

CREATE INDEX IF NOT EXISTS inference_due
    ON inference_jobs(user_id, workspace_id, state, retry_at);

CREATE TABLE IF NOT EXISTS provider_limits (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    connection TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    limits_json TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id, connection),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS oauth_hosts (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    host_id TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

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

CREATE TABLE IF NOT EXISTS swarm_runs (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    state TEXT NOT NULL,
    base TEXT,
    result TEXT,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, id) REFERENCES approvals(user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, session_id) REFERENCES sessions(user_id, workspace_id, id)
);

CREATE TABLE IF NOT EXISTS swarm_steps (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    step TEXT NOT NULL,
    job_id TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id, run_id, step),
    FOREIGN KEY (user_id, workspace_id, run_id) REFERENCES swarm_runs(user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, job_id) REFERENCES inference_jobs(user_id, workspace_id, id)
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

CREATE TABLE IF NOT EXISTS persistent_mode (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    heartbeat_at INTEGER,
    PRIMARY KEY (user_id, workspace_id),
    FOREIGN KEY (user_id, workspace_id) REFERENCES workspaces(user_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS schedule_rules (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    id TEXT NOT NULL,
    definition TEXT NOT NULL,
    next_at INTEGER,
    PRIMARY KEY (user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, id) REFERENCES schedules(user_id, workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scheduled_runs (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    schedule_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (user_id, workspace_id, schedule_id, event_id),
    FOREIGN KEY (user_id, workspace_id, schedule_id) REFERENCES schedules(user_id, workspace_id, id),
    FOREIGN KEY (user_id, workspace_id, run_id) REFERENCES swarm_runs(user_id, workspace_id, id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    read_at TEXT,
    delivery TEXT,
    FOREIGN KEY (user_id, workspace_id, run_id) REFERENCES swarm_runs(user_id, workspace_id, id)
);
CREATE INDEX IF NOT EXISTS notification_scope ON notifications(user_id, workspace_id, id);

CREATE TRIGGER IF NOT EXISTS notify_swarm_insert AFTER INSERT ON swarm_runs BEGIN
    INSERT INTO notifications(user_id, workspace_id, run_id, state)
    VALUES (new.user_id, new.workspace_id, new.id, new.state);
END;
CREATE TRIGGER IF NOT EXISTS notify_swarm_update AFTER UPDATE OF state ON swarm_runs
WHEN old.state <> new.state BEGIN
    INSERT INTO notifications(user_id, workspace_id, run_id, state)
    VALUES (new.user_id, new.workspace_id, new.id, new.state);
END;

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
