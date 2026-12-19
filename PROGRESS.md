# Progress

| Wave | Scope | Status |
| --- | --- | --- |
| 1 | Repo foundation and security docs | Complete |
| 2 | Local orchestrator, sessions, memory, and tools | Complete |
| 3 | Providers, auth, usage limits, and caps | Complete |
| 4 | LangGraph swarm engine and Docker sandboxes | Complete |
| 5 | Persistent scheduler, notifications, and MCP | Complete |
| 6 | Windows desktop command center | Complete (native build pending toolchain) |
| 7 | Azure and Tailscale infrastructure | Complete (cloud deployment pending subscription) |

## Wave 1 verification

- `git check-ignore -- .env .env.local .agent-harness/state.sqlite3-wal scratch/session.jsonl infra/azure/student.local.bicepparam example.pem` matched all six paths.
- `git diff --cached --check` passed for the initial hygiene commit and the Wave 1 documentation commit. Wave 1 has no runtime tests.

## Wave 2 verification

Executed on Windows using CPython 3.12.16 in the workspace virtual environment.

```powershell
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
```

- All 16 tests passed. Tests cover the API, real SQLite ownership constraints and FTS5, JSONL recovery and parallel appends, file scope, and command approval.
- Compilation passed. Running `python -m agent_harness` and requesting `Invoke-RestMethod http://127.0.0.1:8765/health` returned `{"status":"ok"}`.
- Serialized base prompt and four tool schemas measured 271 tokens with `cl100k_base` and 279 with `o200k_base`. AGENTS.md measured 233 and 232 tokens respectively.

## Wave 3 verification

Executed on Windows using CPython 3.12.16. The test scratch directory is inside the ignored workspace directory to avoid ACLs on the system pytest cache.

```powershell
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
$testTemp = ".agent-harness\pytest-$([guid]::NewGuid().ToString('N'))"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q --tb=short -p no:cacheprovider --basetemp $testTemp
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
```

- All 30 tests passed and compilation passed. Coverage includes provider wire formats, an independently signed OAuth identity fixture, rotating refresh tokens, encrypted SQLite storage, concurrent reservations, durable pause/retry/switch behavior, and local and live usage parsing.
- The locked environment check passed. The real loopback CLI returned `{"status":"ok"}` and created an inference agent and task over HTTP.
- Provider contracts use offline HTTP fixtures. Live model calls, real ChatGPT account consent, and a running Ollama instance still need credentials or local model setup. See [provider setup](docs/PROVIDERS_AND_OAUTH.md) for configuration and the ChatGPT preview limitation on hard output caps.

## Wave 4 verification

Executed from the repository root on Windows with Python 3.12.16 and Docker Engine in WSL Ubuntu.

```powershell
wsl.exe -d Ubuntu -- docker build -t agent-harness-sandbox:local infra/docker
wsl.exe -d Ubuntu -- docker compose -f infra/docker/docker-compose.yml --profile playwright config --quiet
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
$env:HARNESS_DOCKER_WSL = "Ubuntu"
$env:HARNESS_TEST_DOCKER = "1"
$testTemp = ".agent-harness\pytest-$([guid]::NewGuid().ToString('N'))"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q --tb=short -p no:cacheprovider --basetemp $testTemp
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
wsl.exe -d Ubuntu -- docker ps -a --filter name=harness- --format '{{.Names}}'
```

- All 35 tests passed, including real concurrent Git worktrees, a non-root read-only Docker run, two failed tests followed by escalation, and a reviewed local integration branch. Compilation and Compose validation passed. No project containers remained.
- Offline provider fixtures exercised the API. Browser tests and live provider calls were outside this verification. Without `HARNESS_TEST_DOCKER`, pytest skips the Docker integration case.
- The run API is synchronous. Paused jobs resume through saved inference steps, with tests rerun in fresh worktrees. A process killed mid-run can leave a running row, temporary Git metadata or a container requiring reconciliation. The test image contains Python and its standard library. Use a project-specific image build for extra test dependencies.

## Wave 5 verification

Executed on Windows with Python 3.12.16 and the Wave 4 sandbox image in WSL Ubuntu.

```powershell
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
$env:HARNESS_DOCKER_WSL = "Ubuntu"
$env:HARNESS_TEST_DOCKER = "1"
$testTemp = ".agent-harness\pytest-$([guid]::NewGuid().ToString('N'))"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q --tb=short -p no:cacheprovider --basetemp $testTemp
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
```

- All 40 tests passed. Compilation and the offline locked environment check passed. The base prompt plus four tool schemas measured 271 tokens on cl100k_base and 279 on o200k_base.
- Verified UTC scheduling, concurrent webhook deduplication, restart persistence, approval gating, interrupted-run handling, notification status, scoped skill snapshots, a real stdio MCP server, and Docker integration. Outbound adapter tests used HTTP and SMTP fixtures. No live messages were sent.
- Persistent mode defaults off and runs while the API process is alive. Each scheduled run needs approval. External delivery is best effort. Inspect interrupted runs before replacing their timer. See README.md and docs/SECURITY.md for setup and recovery.

## Wave 6 verification

Executed on Windows with Node 26.15.1, npm 11.21.3, Python 3.12 and Docker Engine in WSL Ubuntu.

```powershell
Push-Location apps/desktop
npm.cmd run typecheck
npm.cmd run build
npm.cmd run tauri -- info
Pop-Location
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
$env:HARNESS_DOCKER_WSL = "Ubuntu"
$env:HARNESS_TEST_DOCKER = "1"
$testTemp = ".agent-harness\pytest-$([guid]::NewGuid().ToString('N'))"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q --tb=short -p no:cacheprovider --basetemp $testTemp
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
git diff --cached --check
```

- Typecheck, the Vite production build, Python compilation, and the staged diff check passed. All 43 backend tests passed with Docker enabled. New coverage includes preview startup, loopback static content and teardown, notification ID replay, profile and cap persistence, skill creation, and cancellation while preserving in-flight usage accounting.
- A live FastAPI and Vite HTTP smoke test fetched the production UI and script, created a bot through the dev proxy, rejected a cross-origin mutation, and received the SSE workspace snapshot. Browser interaction and the native WebView2 window are unverified.
- Tauri CLI 2.13.1 detected WebView2 120.0.2210.77. Rust, Cargo and Microsoft C++ Build Tools were unavailable, so the native executable was unverified. Live OAuth, provider quota and model switching used no real provider account in Wave 6. See [desktop setup](apps/desktop/README.md).

## Wave 7 verification

- `pytest services/orchestrator/tests -q --tb=short -p no:cacheprovider` passed with 44 tests and 2 Docker integration skips. New tests cover loopback compatibility, required remote tokens, authenticated requests, and origin checks.
- WSL Docker Compose configuration passed with a temporary test token. Bicep CLI 0.50.24 compiled `infra/azure/main.bicep`. Git Bash `bash -n` and the PowerShell parser accepted the deployment scripts and cost guard. `git diff --check` passed.
- The control-plane image was built from a temporary copy of the tracked build inputs. An isolated, read-only container smoke test passed with unauthenticated requests rejected and authenticated health checks accepted. The normal WSL build context could not traverse an existing Windows `services/orchestrator/.pytest_cache` due to an ACL error, even with the cache excluded. Azure deployment, Container Apps, Tailscale connectivity and real cost data remain unverified until a subscription is available.
- The Container Apps profile currently uses ephemeral state. Remote desktop bearer support and Windows worker dispatch are post-v1. OAuth callback and webhook authentication require local mode. Azure budget alerts and the cost guard are delayed early warnings, and the student spending limit has exclusions. See [Azure setup](docs/AZURE_TAILSCALE_SETUP.md).

## Next handoff

Activate the student subscription, verify the spending limit and region/SKU quota, deploy the VM and test Tailscale and authenticated API access. Install the Windows native toolchain and smoke-test the executable with a configured model account, including real sign-in and quota recovery.
