# Agent Harness

Read [PROGRESS.md](PROGRESS.md) for the active wave, exact checks, and handoff. Read the relevant section of [ARCHITECTURE.md](ARCHITECTURE.md) before changing an interface.

- Start with `git status --short --branch`. Preserve user edits and keep each wave focused. Commit verified waves locally with `feat(wave-N): ...`.
- Run real checks before marking work complete. Record commands, results, unverified integrations, and the next concrete task in PROGRESS.md.
- Keep secrets, Azure subscription IDs, Tailscale keys, SQLite files, and JSONL sessions out of Git. Use .env.example for names and safe defaults. Inspect staged changes before committing.
- Keep Windows PowerShell setup copyable. Use Python 3.12+ and concise docstrings for non-obvious behavior.
- Keep worker context bounded. Send scoped file paths and acceptance criteria, and return structured handoffs. Keep authorization and budget checks outside model prompts.
- Keep the local backend on loopback until authenticated private hosting exists. Use real adapters with explicit configuration and test local behavior without credentials.
