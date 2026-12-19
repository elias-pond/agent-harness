# Agent Harness

Agent Harness is a Windows-first project for coordinating low-cost coding agents. The local Python control plane stores branching sessions, compacts active context, and searches workspace memory. The planned desktop command center will show approvals, agent activity, and task dependencies while builds and app previews run on the Windows workstation.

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

In a second PowerShell window, run the checks from the repo root. The tokenizer tests download two public vocabularies on the first run.

```powershell
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
```

[PROGRESS.md](PROGRESS.md) tracks runnable features, verified commands, and the next wave.

## Project notes

- [Architecture](ARCHITECTURE.md) describes the local runtime and optional Azure control plane.
- [Providers and OAuth](docs/PROVIDERS_AND_OAUTH.md) covers model setup, budgets, and ChatGPT sign-in.
- [Security](docs/SECURITY.md) describes development boundaries and public-repo hygiene.
- [Agent instructions](AGENTS.md) give Codex and Freebuff the same verification and handoff rules.
