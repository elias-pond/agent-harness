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

Open [the local API docs](http://127.0.0.1:8765/docs). You can create a session, append messages, fork branches, and add searchable memory there. State is saved under `.agent-harness`. To override the workspace or data path, copy `.env.example` to `.env` and edit the corresponding setting. Provider credentials are unnecessary for this checkpoint.

In a second PowerShell window, run the checks from the repo root. The tokenizer tests download two public vocabularies on the first run.

```powershell
$env:TIKTOKEN_CACHE_DIR = "$PWD\.agent-harness\devtools\tiktoken"
.\.venv\Scripts\python.exe -m pytest services/orchestrator/tests -q
.\.venv\Scripts\python.exe -m compileall -q services/orchestrator/src services/orchestrator/tests
```

[PROGRESS.md](PROGRESS.md) tracks runnable features, verified commands, and the next wave.

## Project notes

- [Architecture](ARCHITECTURE.md) describes the local runtime and optional Azure control plane.
- [Security](docs/SECURITY.md) describes development boundaries and public-repo hygiene.
- [Agent instructions](AGENTS.md) give Codex and Freebuff the same verification and handoff rules.
