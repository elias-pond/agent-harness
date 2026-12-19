# Progress

| Wave | Scope | Status |
| --- | --- | --- |
| 1 | Repo foundation and security docs | Complete |
| 2 | Local orchestrator, sessions, memory, and tools | Complete |
| 3 | Providers, auth, usage limits, and caps | Pending |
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

## Next handoff

**Wave 3** starts with `services/orchestrator/src/agent_harness/`. Build one provider contract on the provider-neutral messages in `context.py`. Use the scoped `usage_events` and `credentials` tables in `schema.sql` for accounting and encrypted storage. Verify supported ChatGPT OAuth registration before adding a login path. Implement the thinking-level mappings, the live/local 5-hour and 7-day readings, hard caps, and durable pause/retry/model-switch state. Keep local verification independent of paid credentials. LangGraph swarm execution and Docker isolation are Wave 4.
