# Agent Harness desktop

The desktop is a Tauri v2 window for the React console. Start the local FastAPI orchestrator in a separate PowerShell session. The console uses its SQLite state and configured model connections.

## Development on Windows

Use Node.js 22.12 or newer and the repository's Python 3.12+ environment. In the repository root, start the backend.

```powershell
.\.venv\Scripts\python.exe -m agent_harness
```

In a second PowerShell session, from the repository root:

```powershell
Set-Location apps/desktop
npm.cmd ci
npm.cmd run dev
```

Open `http://127.0.0.1:5173`. For the native window, stop the standalone Vite process and run `npm.cmd run tauri -- dev` in the same directory. Tauri starts Vite itself. Vite forwards API calls and SSE to `http://127.0.0.1:8765`. If your local OAuth callback uses another port, set `HARNESS_DEV_API` in the Vite session to the matching loopback URL.

For model and credential setup, see [Providers and OAuth](../../docs/PROVIDERS_AND_OAUTH.md). A plain-English bot profile supplies model, thinking level, and instructions for new inference jobs. Choose token and dollar caps when creating a task. Edits to those caps apply at the next dispatch and count recorded usage and in-flight reservations. Swarm caps are part of the approved run snapshot.

Full Autonomy applies to new swarm submissions from the current window after acknowledgement. Start approved or autonomous swarms from the run view. Paused jobs expose the backend's eligible model alternatives. The rolling usage bars use local estimates and configured token limits. The provider weekly reset and rate-limit data appear separately when the provider supplies them.

## Local preview

Build a static site and set `HARNESS_PREVIEW_DIR` to the output directory containing `index.html`, then restart FastAPI. Select a directory intended to be served by HTTP. The preview uses the existing local sandbox image and does not call a provider:

```powershell
docker build -t agent-harness-sandbox:local infra/docker
$env:HARNESS_PREVIEW_DIR = "C:\path\to\site\dist"
.\.venv\Scripts\python.exe -m agent_harness
```

For WSL, build the image in the configured distribution and set `HARNESS_DOCKER_WSL` in the backend session. **Preview → Start** starts a read-only static server on a Docker-assigned loopback port. **Refresh** reloads the sandboxed frame after a rebuild into the same directory. **Stop** removes the container. Sites that need a backend or same-origin browser storage require a separate development workflow.

**Kill All Agents** cancels pending and active work, disables scheduled dispatch, and stops managed swarm and preview containers. Calls already sent to a provider may finish and record usage. Git branches published before cancellation remain available. Use one orchestrator process for desktop preview and container management. After a hard process exit, inspect Docker for orphaned `harness-preview-*` containers before restarting.

## Build

```powershell
Set-Location apps/desktop
npm.cmd run typecheck
npm.cmd run build
```

To build the native `.exe`, install **Rust and Cargo** with the MSVC toolchain and **Microsoft C++ Build Tools** with the *Desktop development with C++* workload. The window requires the **Microsoft Edge WebView2 Runtime**. Check them with `npm.cmd run tauri -- info`. [Tauri Windows prerequisites](https://v2.tauri.app/start/prerequisites/#windows)

```powershell
npm.cmd run tauri -- build
```

The executable is built under `src-tauri/target/release/`. It opens `http://127.0.0.1:8765/desktop/` with no application IPC capabilities. To serve the built UI, start FastAPI from the repo root with:

```powershell
$env:HARNESS_DESKTOP_DIST = "apps/desktop/dist"
.\.venv\Scripts\python.exe -m agent_harness
```

The same URL works in a browser. The executable expects the orchestrator and the built UI on the local machine.
