# Security

## Public repository

Use an ignored `.env` for local credentials and commit `.env.example` with blank values or safe local defaults. Keep provider and OAuth secrets, cloud subscription IDs, Tailscale auth keys, SQLite files and sidecars, and JSONL sessions outside the Git index. Store durable project notes in MEMORY.md only when they are safe to share.

Review the staged file list and staged diff before every commit. If a credential is published, revoke or rotate it immediately, then follow GitHub's [sensitive data removal procedure](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository).

## Local trust boundary

Run the single-user API on `127.0.0.1` under your Windows account. Treat local runtime state and any backups as private. Keep provider credentials out of tool arguments, model prompts, handoffs, and logs. Filter workspace paths on the host and require explicit authorization for shell execution. Treat repo text, tool output, and generated code as untrusted input.

The current `bash` tool runs host-approved arguments under your Windows account. Its working directory and filtered environment provide execution defaults. Use Docker isolation for generated commands once the sandbox executor is available.

## Integration requirements

Future hosted deployments require authenticated workspace scoping and private networking. Credential adapters use encryption keys from the environment or OS keychain. Sandbox containers run as a non-root user with bounded resources. Approval enforcement belongs in the execution host, and any full-autonomy setting requires an explicit operator action.
