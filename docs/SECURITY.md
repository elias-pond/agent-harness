# Security

## Public repository

Use an ignored `.env` for local credentials and commit `.env.example` with blank values or safe local defaults. Keep provider and OAuth secrets, cloud subscription IDs, Tailscale auth keys, SQLite files and sidecars, and JSONL sessions outside the Git index. Store durable project notes in MEMORY.md only when they are safe to share.

Review the staged file list and staged diff before every commit. If a credential is published, revoke or rotate it immediately, then follow GitHub's [sensitive data removal procedure](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository).

## Local trust boundary

Run the single-user API on `127.0.0.1` under your Windows account. Treat local runtime state and any backups as private. Keep provider credentials out of tool arguments, model prompts, handoffs, and logs. Filter workspace paths on the host and require explicit authorization for shell execution. Treat repo text, tool output, and generated code as untrusted input.

The Python `bash` tool runs host-approved arguments under your Windows account. Swarms accept file proposals only. The host owns Git operations and executes the operator's test arguments inside a project container with networking disabled. The project worktrees are mounted read-only and share a container and scratch space. Use one trusted project per run and keep sensitive data out of tracked files. The separate Playwright Compose profile has network access for package installation.

Approval covers the whole submitted run, including its model destinations and retry attempts. Full Autonomy bypasses that prompt for one run and requires both `full_autonomy` and `warning_acknowledged` to be true. Clients must display the risk warning before requesting this mode. Worker models can replace approved file contents. Review local branches before integrating into your working branch. Swarms have no push, deployment or file-deletion operations.

## Background work

Use a dedicated random token for webhook authentication. Treat delivery IDs as nonsecret identifiers. Keep notification URLs, SMTP credentials and bot tokens in private configuration. Grant access to the ignored MCP configuration only to trusted operators. Approving discovery starts the configured executable locally, so review its path and arguments first. Use the local notification inbox for delivery status.

Scheduled work requires a new approval per occurrence. Disabling persistent mode stops new timer dispatch and webhook intake. Active runs and previously authorized inference retries can still finish. On restart, inspect interrupted runs, their local branches, temporary worktrees and project containers before deciding whether to resubmit. An interrupted run holds its timer to prevent duplicate execution. Disable that rule and create a replacement after inspection.

## Integration requirements

For a non-loopback `HARNESS_BIND_HOST`, the packaged entrypoint requires `HARNESS_API_TOKEN` and rejects requests without its bearer header. Set exact additional hostnames with `HARNESS_ALLOWED_HOSTS`. This is a shared single-user credential, and authorization grants access to the whole workspace. Send it only over an encrypted private connection such as Tailscale. Reverse proxies must not bypass the guard, and direct Uvicorn invocations must use the same bind setting. Browser OAuth callbacks and the webhook route cannot supply both their existing flow and the bearer header. Use local mode for those flows.

Future hosted deployments require authenticated workspace scoping and private networking. Credential adapters use encryption keys from the environment or OS keychain. Sandbox containers run as a non-root user with bounded resources. Approval enforcement belongs in the execution host, and any full-autonomy setting requires an explicit operator action.
