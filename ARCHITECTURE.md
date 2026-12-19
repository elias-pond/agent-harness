# Agent Harness architecture

The Windows desktop app is the operator console. Local sandboxes build and test apps, and the console embeds their loopback previews. An optional Linux deployment runs an independent orchestrator. Authenticated dispatch from that host to a Windows worker is planned post-v1.

```mermaid
flowchart LR
    subgraph Windows["Windows workstation"]
        Desktop["Tauri desktop"]
        API["Local FastAPI and SQLite"]
        Worker["Project worker and Git worktrees"]
        Sandbox["Project Docker container"]
        Preview["Loopback app preview"]
        Desktop --> API
        API --> Worker
        Worker --> Sandbox --> Preview
        Desktop --> Preview
    end
    subgraph Azure["Optional Azure control plane"]
        Control["Private scheduler and approvals API"]
        State["Persistent control-plane state"]
        Control --> State
    end
    Worker -.->|Planned dispatch| Control
```

## Local core

FastAPI provides the local interface on `127.0.0.1:8765`. SQLite holds workspace ownership and indexes opted-in memory via FTS5. Session logs use provider-neutral JSONL records and named branch heads. A rewind moves a branch head to an ancestor. A fork creates an independent branch at an existing event. Compaction keeps up to eight recent messages within 16 KiB of UTF-8 text and a separate 2 KiB extract of older messages. The original events stay in the log. The local implementation replays the log on access and uses a SQLite write lock to serialize appends.

The four default tool schemas are `read`, `write`, `edit`, and `bash`. The Python tool registry checks exact file paths and requires a host-approved argument list for command execution. It has no HTTP execution route. Repo guidance lives in AGENTS.md and durable notes live in MEMORY.md. The Python `recall` tool searches SQLite and can load repo notes on demand. LangGraph is installed for the Wave 4 worker lifecycle.

## Planned orchestration and deployment

- **Wave 3** adds provider adapters, thinking-level mappings, encrypted credentials, rolling usage and hard caps. The inference service reserves budget and persists the request in SQLite before contacting a provider. Rate-limit pauses preserve state for retry or provider switching. ChatGPT plan requests use the OSS sign-in flow and require uncapped job budgets because its preview endpoint omits a hard output limit. See [provider setup](docs/PROVIDERS_AND_OAUTH.md).
- **Wave 4** runs a LangGraph plan, parallel delegation, and review sequence. The Headmaster can split a packet into disjoint 2–5 file assignments when dynamic spawning is enabled. Children divide the packet token allowance and each has its own step and dollar ceiling. Up to four workers run concurrently. Two failed attempts advance only that worker to the mid tier, then two further failures advance it to the Headmaster. Model calls share a worker task budget across tiers. The planner and reviewer have separate budgets. Provider pauses retain job IDs in SQLite for replay. Session branches hold the goal and handoff cards. Each run checks out a pinned HEAD, combines worker commits in a temporary checkout and publishes a local integration branch after Docker tests and model review pass.
- **Wave 5** runs separate lifespan tasks for inference retries, schedule ticks, approved dispatch and notification delivery. SQLite stores timer deadlines, webhook receipts and the inbox. One transaction creates each scheduled run and its approval. SQLite triggers record swarm transitions so the inbox survives process restarts. Per-run file locks distinguish a live worker from an abandoned run. Role skills load into the approval snapshot, and the separate MCP discovery endpoint launches only configured stdio servers.
- **Wave 6** serves the compiled React console from FastAPI and uses the same loopback origin in Tauri. SSE replays durable notifications by ID and emits updated task, job, and run snapshots. The static preview uses an operator-configured build directory mounted read-only in a loopback-published Docker container. The sandboxed preview frame has no desktop IPC. Panic cancellation fences new claims on cancelled work, disables scheduled dispatch, and stops containers managed by the local process. In-flight provider calls retain their reservations until accounting completes.
- **Wave 7** adds an optional bearer guard for non-loopback binds and Azure deployment templates. The current desktop communicates with its local API. Remote worker dispatch, remote desktop authentication, and production-ready Container Apps persistence are post-v1 work.

See [SECURITY.md](docs/SECURITY.md) for local development and integration boundaries.
