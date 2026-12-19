# Progress

| Wave | Scope | Status |
| --- | --- | --- |
| 1 | Repo foundation and security docs | Complete |
| 2 | Local orchestrator, sessions, memory, and tools | Pending |
| 3 | Providers, auth, usage limits, and caps | Pending |
| 4 | LangGraph swarm engine and Docker sandboxes | Pending |
| 5 | Persistent scheduler, notifications, and MCP | Pending |
| 6 | Windows desktop command center | Pending |
| 7 | Azure, Tailscale, and end-to-end verification | Pending |

## Wave 1 verification

- `git check-ignore -- .env .env.local .agent-harness/state.sqlite3-wal scratch/session.jsonl infra/azure/student.local.bicepparam example.pem` matched all six paths.
- `git diff --cached --check` passed for the initial hygiene commit, which contains only the two configuration files. Wave 1 has no runtime tests.

## Next handoff

Wave 2 builds the local FastAPI and SQLite core. Use Python 3.12+, keep the API loopback-only, and exercise real temporary SQLite and JSONL files. Start with the Windows setup in README.md.
