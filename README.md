# Agent Harness

Agent Harness is a Windows-first desktop console and local Python orchestrator for coordinating coding agents. It combines approval-gated LangGraph swarms, isolated Git worktrees, Docker test sandboxes, and provider-aware budgets.

```mermaid
flowchart LR
    Desktop["Tauri desktop"] --> API["Loopback FastAPI + SQLite"]
    API --> Swarm["LangGraph swarm"]
    Swarm --> Worktrees["Git worktrees"]
    Worktrees --> Sandbox["Docker test sandbox"]
    Desktop --> Preview["Local Docker preview"]
    API --> Providers["API keys or ChatGPT OAuth"]
```

The core prompt and four tool schemas measure 271 tokens with cl100k_base and 279 with o200k_base. Runs keep scoped worker handoffs and model budgets, and the desktop provides approvals, usage estimates, notifications, and a panic control. Optional Azure infrastructure runs a separate orchestrator with bearer authentication. Remote desktop support and Windows worker dispatch are planned post-v1.

## Windows quickstart

Install [Git for Windows](https://git-scm.com/install/windows) and [Python 3.12 or newer](https://www.python.org/downloads/windows/). Open PowerShell in the repository. Check the interpreter and create a project environment.

```powershell
py --version
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\services\orchestrator[test]"
.\.venv\Scripts\python.exe -m agent_harness
```

Use `python` in place of `py` if your installation provides that command. Calling the virtual environment's Python directly works without activating a PowerShell script. See the [Python Windows guide](https://docs.python.org/3.12/using/windows.html) and [virtual environment reference](https://docs.python.org/3.12/library/venv.html).

Open [the local API docs](http://127.0.0.1:8765/docs). You can create sessions, fork branches, add searchable memory, and run inference jobs there. State is saved under `.agent-harness`. Copy `.env.example` to `.env` to configure providers or override the workspace and data paths. Sessions and memory work without provider credentials.

For the desktop, install Node.js 22.12 or newer. In a second PowerShell window, run:

```powershell
Set-Location apps/desktop
npm.cmd ci
npm.cmd run dev
```

Open `http://127.0.0.1:5173`. Building the native Tauri `.exe` requires Rust and Cargo with the MSVC toolchain, Microsoft C++ Build Tools with the Desktop development with C++ workload, and the WebView2 runtime. See the [desktop guide](apps/desktop/README.md).

In a second PowerShell window, run the checks from the repo root. The tokenizer tests download two public vocabularies on the first run.

```powershell
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
```

[PROGRESS.md](PROGRESS.md) tracks runnable features, verified commands, and the next wave.

## Run a swarm

Choose an existing Git repository with an initial commit and a configured Git identity. Set `HARNESS_WORKSPACE_ROOT` to its root and configure the model connections in [provider setup](docs/PROVIDERS_AND_OAUTH.md). Build the sandbox once from the Agent Harness root. For native Docker use `docker build -t agent-harness-sandbox:local infra/docker`. For Docker inside Ubuntu, set `HARNESS_DOCKER_WSL=Ubuntu` in `.env` and run the following command.

```powershell
wsl.exe -d Ubuntu -- docker build -t agent-harness-sandbox:local infra/docker
```

Start the API. In the [interactive docs](http://127.0.0.1:8765/docs), submit this example to `POST /swarms` after adapting its paths and model aliases. The example uses one local model at every tier. Select distinct connections for cost-based escalation.

```json
{
  "goal": "Implement and test addition",
  "packets": [{
    "goal": "Add a two-argument add function and unittest coverage",
    "paths": ["addition.py", "test_addition.py"],
    "criteria": ["Handle negative integers", "Cover zero and positive integers"]
  }],
  "headmaster": {"connection": "local", "thinking": "high"},
  "worker": {"connection": "local", "thinking": "low"},
  "mid": {"connection": "local", "thinking": "medium"},
  "dynamic": false,
  "test": ["python", "-m", "unittest", "test_addition"]
}
```

Review the returned action, including files, model destinations, budget and command. Use `POST /swarms/{id}/decision` with `{"approve":true}` or `{"approve":false}`. Start approved work with `POST /swarms/{id}/run` and inspect it through `GET /swarms/{id}`. If paused, resolve the listed inference jobs and call the run endpoint again. Review the resulting local branch with `git diff HEAD...harness/<id>`.

Omit the test command for a Git-only run. Successful workers leave review branches under `harness/<id>/worker-*` and integration stays blocked. For optional browser tests, set `HARNESS_UI_PROJECT` to the absolute path of a trusted UI test directory and run `docker compose -f infra/docker/docker-compose.yml --profile playwright run --rm playwright`. This standalone profile downloads the matching Python package and runs unittest discovery with browser binaries available.

## Persistent mode

Keep the local API running. In the [API docs](http://127.0.0.1:8765/docs), use `PUT /persistent` with `{"enabled":true}`. The setting survives restarts. Save the swarm example above as a local PowerShell object to create an interval schedule.

```powershell
$api = 'http://127.0.0.1:8765'
$spec = Get-Content -Raw .agent-harness\swarm.json | ConvertFrom-Json
$rule = @{ kind = 'heartbeat'; seconds = 3600; spec = $spec }
Invoke-RestMethod "$api/schedules" -Method Post -ContentType application/json -Body ($rule | ConvertTo-Json -Depth 12)
Invoke-RestMethod "$api/notifications?after=0"
```

Use `kind = 'cron'` with `cron = '0 9 * * 1-5'` for weekdays at 09:00 UTC, or `kind = 'webhook'` with only the spec. Each trigger requests a fresh approval. Approve the run through the swarm decision endpoint and the runner starts it automatically. Timers coalesce missed intervals while an earlier request is outstanding. Pause individual rules with `PUT /schedules/{id}` and `{"enabled":false}`. Inspect the last poll through `GET /persistent`.

To accept local webhook signals, configure `HARNESS_WEBHOOK_TOKEN` in the ignored environment and restart. Send `POST /hooks/{id}` with headers `Authorization: Bearer <token>` and `Idempotency-Key: <unique-delivery-id>`. Only the saved spec controls the run. Repeating the same delivery ID returns the same run.

Notification history is available at `GET /notifications?after=<last-id>` in pages of 100. Mark an item read with `POST /notifications/{id}/read`. To enable external alerts, configure the matching destination in `.env.example` through your private `.env`. Discord, Slack and generic webhooks use HTTPS. Telegram requires a bot token and chat ID. Email uses SMTP over TLS, port 465 by default. External messages contain only a run ID and state. Delivery is best effort, with per-channel status in the local inbox.

## On-demand skills and MCP

List Markdown skills with `GET /skills` and read one with `GET /skills/review-diff`. Set `"skill":"review-diff"` on a reviewer role to include that file in the approved run. Skill files are limited to 8 KiB. The base prompt keeps its four core tools.

For MCP discovery, set `HARNESS_MCP_FILE=.agent-harness/mcp.json`. Map each server name to a trusted executable and argument list, for example `{"project":{"command":"python","args":["C:/tools/project_server.py"]}}`. Use the absolute path of your installed server or interpreter. Submit `{"server":"project","query":"search","approve_launch":true}` to `POST /tool_search`. The configured process runs under your account during discovery. The response contains up to five matching tool schemas. Discovery never calls the tools.

## Project notes

- [Architecture](ARCHITECTURE.md) describes the local runtime and optional Azure control plane.
- [Providers and OAuth](docs/PROVIDERS_AND_OAUTH.md) covers model setup, budgets, and ChatGPT sign-in.
- [Security](docs/SECURITY.md) describes development boundaries and public-repo hygiene.
- [Agent instructions](AGENTS.md) give Codex and Freebuff the same verification and handoff rules.
