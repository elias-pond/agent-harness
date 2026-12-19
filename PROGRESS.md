# Progress

| Wave | Scope | Status |
| --- | --- | --- |
| 1 | Repo foundation and security docs | Complete |
| 2 | Local orchestrator, sessions, memory, and tools | Complete |
| 3 | Providers, auth, usage limits, and caps | Complete |
| 4 | LangGraph swarm engine and Docker sandboxes | Pending |
| 5 | Persistent scheduler, notifications, and MCP | Pending |
| 6 | Windows desktop command center | Pending |
| 7 | Azure, Tailscale, and end-to-end verification | Pending |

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

## Next handoff

**Wave 4** builds the LangGraph Headmaster and worker lifecycle. Use `Inference.create_job()` and `Inference.run()` for bounded generation, and use `SessionStore` to resume branch context. Treat paused and uncertain jobs as durable transitions. Keep provider retry attempts separate from the two worker test failures that trigger escalation for one subtask. Next implement scoped worktree task packets, structured handoffs, review and merge, Docker and the Playwright profile, and durable approvals before execution. Test the sandbox with local, credential-free commands.
