# Agent Harness

Agent Harness is a Windows-first project for coordinating low-cost coding agents. The planned command center shows approvals, agent activity, and task dependencies while running builds and app previews on the Windows workstation. An optional Azure scheduler provides always-on dispatch over Tailscale.

## Windows quickstart

Install [Git for Windows](https://git-scm.com/install/windows) and [Python 3.12 or newer](https://www.python.org/downloads/windows/). Open PowerShell in the repository. Check the interpreter and create a project environment.

```powershell
py --version
py -m venv .venv
.\.venv\Scripts\python.exe --version
```

Use `python` in place of `py` if your installation provides that command. Calling the virtual environment's Python directly works without activating a PowerShell script. See the [Python Windows guide](https://docs.python.org/3.12/using/windows.html) and [virtual environment reference](https://docs.python.org/3.12/library/venv.html).

This checkpoint establishes repository conventions and the architecture. [PROGRESS.md](PROGRESS.md) tracks runnable features and verified commands.

## Project notes

- [Architecture](ARCHITECTURE.md) describes the local runtime and optional Azure control plane.
- [Security](docs/SECURITY.md) describes development boundaries and public-repo hygiene.
- [Agent instructions](AGENTS.md) give Codex and Freebuff the same verification and handoff rules.
